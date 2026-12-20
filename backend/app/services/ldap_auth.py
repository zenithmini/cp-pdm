"""AD／LDAP 登入與人員同步（P9）。

- 登入：服務帳號查出使用者 DN → 用使用者自己的密碼 bind 驗證 → 讀姓名、Email、群組
- 角色由 AD 群組決定（管理員 > 工程師 > 檢視者），三個角色群組都不在的人不能登入
- PDM 群組可以對應一個 AD 群組，登入與同步時自動加入／移除成員
- 每日同步：建立角色群組裡還沒登入過的人，停用已離開群組或在 AD 被停用的人；
  AD 連不上時整批中止，不會停用任何人
- 巢狀群組用逐層查詢 member，AD、OpenLDAP 都適用
"""

import logging
import ssl
from dataclasses import dataclass, field
from datetime import datetime

from ldap3 import BASE, FIRST, SUBTREE, Connection, Server, ServerPool, Tls
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Group, Role, SystemSetting, User, utcnow
from app.services import audit

log = logging.getLogger("pdm.ldap")

LDAP_PASSWORD_HASH = "!ldap"  # AD 帳號不使用本機密碼，任何密碼都驗證不過
SYNC_KEY = "ldap_sync_status"
SYNC_MAX_AGE_HOURS = 26
MAX_DEPTH = 10  # 巢狀群組最多展開幾層
UAC_DISABLED = 0x2  # userAccountControl：帳號已停用
STRATEGY = "SYNC"  # 測試時換成 MOCK_SYNC
USER_ATTRS = ["sAMAccountName", "uid", "displayName", "cn", "mail", "memberOf", "userAccountControl", "objectClass"]


class LdapError(Exception):
    """AD 回應了，但這次操作失敗（例如找不到使用者）。"""


class LdapUnavailable(Exception):
    """連不到 AD 或服務帳號無法登入。"""


@dataclass
class LdapUser:
    dn: str
    username: str
    display_name: str
    email: str
    groups: set[str] = field(default_factory=set)  # 所屬群組 DN（小寫，含巢狀）
    disabled: bool = False


# ---------------------------------------------------------------- 連線


def enabled() -> bool:
    return get_settings().ldap_enabled


def _server():
    s = get_settings()
    tls = None
    if s.ldap_ca_file:
        tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=s.ldap_ca_file)
    else:
        tls = Tls(validate=ssl.CERT_REQUIRED)
    servers = [
        Server(u.strip(), connect_timeout=s.ldap_timeout, tls=tls, get_info="NO_INFO")
        for u in s.ldap_url.split(",")
        if u.strip()
    ]
    if not servers:
        raise LdapUnavailable("沒有設定 PDM_LDAP_URL")
    return ServerPool(servers, FIRST, active=1, exhaust=30) if len(servers) > 1 else servers[0]


def _connect(user: str, password: str) -> Connection | None:
    """bind 成功回傳連線；帳密錯誤回傳 None；連不上拋 LdapUnavailable。"""
    s = get_settings()
    try:
        conn = Connection(
            _server(), user=user, password=password, client_strategy=STRATEGY,
            receive_timeout=s.ldap_timeout * 2, raise_exceptions=False, read_only=True,
        )
        if s.ldap_start_tls and STRATEGY == "SYNC":
            conn.open()
            conn.start_tls()
        if not conn.bind():
            if conn.result and conn.result.get("description") == "invalidCredentials":
                return None
            raise LdapUnavailable(f"AD 拒絕登入：{conn.result.get('description') if conn.result else '未知原因'}")
        return conn
    except LDAPException as e:
        raise LdapUnavailable(f"連不到 AD：{e}") from e


def service_connection() -> Connection:
    s = get_settings()
    conn = _connect(s.ldap_bind_dn, s.ldap_bind_password)
    if conn is None:
        raise LdapUnavailable("服務帳號（PDM_LDAP_BIND_DN）的密碼錯誤或帳號被停用")
    return conn


# ---------------------------------------------------------------- 查詢


def normalize_username(username: str) -> str:
    """COMPANY\\amy、amy@company.local、AMY → amy。"""
    u = username.strip()
    if "\\" in u:
        u = u.split("\\", 1)[1]
    if "@" in u:
        u = u.split("@", 1)[0]
    return u.lower()


def _first(entry, *names) -> str:
    for n in names:
        if n in entry and entry[n].value:
            v = entry[n].value
            return str(v[0] if isinstance(v, list) else v)
    return ""


def _to_user(conn: Connection, entry) -> LdapUser:
    uac = _first(entry, "userAccountControl")
    return LdapUser(
        dn=entry.entry_dn,
        username=normalize_username(_first(entry, "sAMAccountName", "uid")),
        display_name=_first(entry, "displayName", "cn") or _first(entry, "sAMAccountName", "uid"),
        email=_first(entry, "mail"),
        groups=groups_of(conn, entry),
        disabled=bool(uac.isdigit() and int(uac) & UAC_DISABLED),
    )


def find_user(conn: Connection, username: str) -> LdapUser | None:
    s = get_settings()
    flt = s.ldap_user_filter.replace("{username}", escape_filter_chars(normalize_username(username)))
    conn.search(s.ldap_base_dn, flt, SUBTREE, attributes=USER_ATTRS, size_limit=2)
    if len(conn.entries) != 1:
        return None
    return _to_user(conn, conn.entries[0])


def _read(conn: Connection, dn: str, attrs: list[str]):
    conn.search(dn, "(objectClass=*)", BASE, attributes=attrs)
    return conn.entries[0] if conn.entries else None


def groups_of(conn: Connection, entry) -> set[str]:
    """使用者所屬的群組 DN（小寫）。開啟巢狀群組時往上展開群組的群組。"""
    s = get_settings()
    direct = set()
    if "memberOf" in entry and entry["memberOf"].values:
        direct = {str(g) for g in entry["memberOf"].values}
    else:  # 沒有 memberOf 的目錄（例如未開 memberof overlay 的 OpenLDAP）：反查 member
        conn.search(s.ldap_base_dn, f"(member={escape_filter_chars(entry.entry_dn)})", SUBTREE, attributes=["cn"])
        direct = {e.entry_dn for e in conn.entries}
    found = {g.lower() for g in direct}
    if not s.ldap_nested_groups:
        return found
    frontier = set(direct)
    for _ in range(MAX_DEPTH):
        nxt = set()
        for g in frontier:
            conn.search(s.ldap_base_dn, f"(member={escape_filter_chars(g)})", SUBTREE, attributes=["cn"])
            for e in conn.entries:
                if e.entry_dn.lower() not in found:
                    found.add(e.entry_dn.lower())
                    nxt.add(e.entry_dn)
        if not nxt:
            break
        frontier = nxt
    return found


def group_member_users(conn: Connection, group_dn: str) -> list[LdapUser]:
    """群組（含巢狀群組）裡的全部使用者。"""
    s = get_settings()
    users: dict[str, LdapUser] = {}
    seen: set[str] = set()
    frontier = [group_dn]
    for _ in range(MAX_DEPTH + 1):
        nxt = []
        for g in frontier:
            if g.lower() in seen:
                continue
            seen.add(g.lower())
            entry = _read(conn, g, ["member"])
            if entry is None:
                raise LdapError(f"找不到 AD 群組 {g}")
            for m in entry["member"].values if "member" in entry else []:
                m = str(m)
                me = _read(conn, m, USER_ATTRS)
                if me is None:
                    continue
                classes = {str(c).lower() for c in me["objectClass"].values} if "objectClass" in me else set()
                if "group" in classes or "groupofnames" in classes:
                    if s.ldap_nested_groups:
                        nxt.append(m)
                elif m.lower() not in users:
                    users[m.lower()] = _to_user(conn, me)
        if not nxt:
            break
        frontier = nxt
    return list(users.values())


# ---------------------------------------------------------------- 角色與同步


def role_groups() -> list[tuple[Role, str]]:
    s = get_settings()
    pairs = [(Role.admin, s.ldap_admin_group), (Role.engineer, s.ldap_engineer_group), (Role.viewer, s.ldap_viewer_group)]
    return [(r, g) for r, g in pairs if g]


def role_for(groups: set[str]) -> Role | None:
    for role, g in role_groups():
        if g.lower() in groups:
            return role
    return None


def authenticate(username: str, password: str) -> LdapUser | None:
    """驗證 AD 帳密。帳密錯誤或找不到人回傳 None；AD 連不上拋 LdapUnavailable。"""
    if not password:  # 空密碼在 AD 會變成匿名 bind 而回傳成功，一律拒絕
        return None
    conn = service_connection()
    try:
        found = find_user(conn, username)
    finally:
        conn.unbind()
    if not found or found.disabled:
        return None
    user_conn = _connect(found.dn, password)
    if user_conn is None:
        return None
    user_conn.unbind()
    return found


def upsert_user(db: Session, lu: LdapUser, actor: User | None = None) -> tuple[User | None, str]:
    """依 AD 資料建立或更新 PDM 帳號；回傳 (使用者, 動作)。沒有角色時不建立、已存在的停用。"""
    role = role_for(lu.groups)
    user = db.scalar(select(User).where(User.username == lu.username))
    if user and user.auth_source != "ldap":
        return user, "local"  # 本機帳號不受 AD 影響，要轉換請管理員按「改用 AD 登入」
    if role is None or lu.disabled:
        if user and user.is_active:
            user.is_active = False
            audit.log(db, actor, "update", "user", user.id, username=user.username, is_active=False, source="AD 同步")
            return user, "disabled"
        return user, "skipped"
    action = "updated"
    if not user:
        user = User(username=lu.username, password_hash=LDAP_PASSWORD_HASH, auth_source="ldap", role=role)
        db.add(user)
        action = "created"
    changes = {}
    for attr, value in (
        ("display_name", lu.display_name or lu.username),
        ("email", lu.email or user.email or ""),
        ("role", role),
        ("is_active", not user.admin_disabled),
        ("ldap_dn", lu.dn),
    ):
        if getattr(user, attr) != value:
            changes[attr] = value.value if isinstance(value, Role) else value
            setattr(user, attr, value)
    user.synced_at = utcnow()
    db.flush()
    if action == "created":
        audit.log(db, actor, "create", "user", user.id, username=user.username, role=role.value, source="AD")
    elif set(changes) - {"ldap_dn"}:
        audit.log(db, actor, "update", "user", user.id, username=user.username, source="AD 同步", **{k: v for k, v in changes.items() if k != "ldap_dn"})
    _sync_groups(db, user, lu.groups, actor)
    return user, action if (action == "created" or changes) else "unchanged"


def _sync_groups(db: Session, user: User, ad_groups: set[str], actor: User | None) -> None:
    mapped = db.scalars(select(Group).where(Group.ldap_group.is_not(None), Group.ldap_group != "")).all()
    for g in mapped:
        should = g.ldap_group.lower() in ad_groups
        has = user in g.members
        if should and not has:
            g.members.append(user)
            audit.log(db, actor, "update", "group", g.id, name=g.name, added=user.display_name, source="AD 同步")
        elif has and not should:
            g.members.remove(user)
            audit.log(db, actor, "update", "group", g.id, name=g.name, removed=user.display_name, source="AD 同步")


def sync_all(db: Session, actor: User | None = None) -> dict:
    """同步全部 AD 人員。連不上 AD 時拋 LdapUnavailable，不做任何停用。"""
    started = utcnow()
    stats = {"created": 0, "updated": 0, "disabled": 0, "unchanged": 0, "errors": []}
    try:
        conn = service_connection()
        try:
            people: dict[str, LdapUser] = {}
            for _, g in role_groups():
                for lu in group_member_users(conn, g):
                    people.setdefault(lu.username, lu)
            # PDM 裡的 AD 帳號，但不在任何角色群組 → 重新查一次（可能被移出群組、停用或刪除）
            others = db.scalars(select(User).where(User.auth_source == "ldap")).all()
            missing = {}
            for u in others:
                if u.username not in people:
                    missing[u.username] = find_user(conn, u.username)
        finally:
            conn.unbind()
    except (LdapUnavailable, LdapError, LDAPException) as e:
        _record(db, started, ok=False, error=str(e), stats=stats, actor=actor)
        raise LdapUnavailable(str(e)) from e

    for lu in people.values():
        try:
            _, action = upsert_user(db, lu, actor)
            if action in stats:
                stats[action] += 1
        except Exception as e:  # noqa: BLE001 —— 一個人失敗不影響其他人
            log.exception("sync %s failed", lu.username)
            stats["errors"].append(f"{lu.username}：{e}")
    for username, lu in missing.items():
        user = db.scalar(select(User).where(User.username == username))
        if lu is None:  # AD 已刪除
            if user.is_active:
                user.is_active = False
                audit.log(db, actor, "update", "user", user.id, username=username, is_active=False, source="AD 同步（AD 找不到帳號）")
                stats["disabled"] += 1
            continue
        _, action = upsert_user(db, lu, actor)
        if action in stats:
            stats[action] += 1
    _record(db, started, ok=True, error="", stats=stats, actor=actor)
    return stats


def _record(db: Session, started: datetime, ok: bool, error: str, stats: dict, actor: User | None) -> None:
    row = db.get(SystemSetting, SYNC_KEY) or SystemSetting(key=SYNC_KEY, value={})
    value = {**(row.value or {}), "last_run_at": started.isoformat(), "ok": ok, "error": error[:1000], **{k: stats[k] for k in ("created", "updated", "disabled")}, "errors": stats["errors"][:20]}
    if ok:
        value["last_success_at"] = started.isoformat()
    row.value = value
    db.add(row)
    audit.log(db, actor, "ldap_sync", "system", None, ok=ok, error=error or None, created=stats["created"], updated=stats["updated"], disabled=stats["disabled"])
    db.flush()


def sync_status(db: Session) -> dict:
    row = db.get(SystemSetting, SYNC_KEY)
    return dict(row.value) if row and row.value else {}


def diagnose(username: str) -> dict:
    """給管理員設定 AD 時檢查：服務帳號能否登入、找不找得到人、群組與角色。"""
    out: dict = {"service_bind": False, "found": False}
    conn = service_connection()
    out["service_bind"] = True
    try:
        lu = find_user(conn, username) if username else None
    finally:
        conn.unbind()
    if lu:
        role = role_for(lu.groups)
        out.update(
            found=True,
            dn=lu.dn,
            username=lu.username,
            display_name=lu.display_name,
            email=lu.email,
            disabled=lu.disabled,
            groups=sorted(lu.groups),
            role=role.value if role else None,
        )
    return out
