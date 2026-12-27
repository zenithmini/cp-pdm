"use client";

import { Alert, App, Button, Card, Descriptions, Form, Input, Space, Tag } from "antd";
import { useState } from "react";
import LineCard from "@/components/line/LineCard";
import { api, ROLES, type User } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

/** 我的帳號：改密碼、姓名、單位、Email（AD 帳號由 AD 管理） */
export default function AccountPage() {
  const me = useCurrentUser();
  const { message } = App.useApp();
  const [pwForm] = Form.useForm();
  const [infoForm] = Form.useForm();
  const [busy, setBusy] = useState<"pw" | "info" | null>(null);
  const isLdap = me.auth_source === "ldap";

  async function changePassword() {
    const v = await pwForm.validateFields().catch(() => null);
    if (!v) return;
    setBusy("pw");
    try {
      await api("/api/auth/change-password", {
        method: "POST",
        json: { old_password: v.old_password, new_password: v.new_password },
      });
      message.success("密碼已更新");
      pwForm.resetFields();
      window.dispatchEvent(new Event("pdm:user-changed"));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function saveInfo() {
    const v = await infoForm.validateFields().catch(() => null);
    if (!v) return;
    setBusy("info");
    try {
      await api<User>("/api/auth/me", { method: "PATCH", json: v });
      message.success("已儲存");
      window.dispatchEvent(new Event("pdm:user-changed"));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Space direction="vertical" size={16} style={{ width: "100%", maxWidth: 640 }}>
      {me.must_change_password && (
        <Alert
          type="error"
          showIcon
          message="請先設定自己的密碼"
          description="你的密碼是管理員設定的（新帳號或臨時密碼），改成只有你知道的密碼後才能使用系統。"
        />
      )}
      <Card title="我的帳號">
        <Descriptions size="small" column={1}>
          <Descriptions.Item label="帳號">{me.username}</Descriptions.Item>
          <Descriptions.Item label="角色">{ROLES[me.role]}</Descriptions.Item>
          <Descriptions.Item label="職務">
            <span data-testid="my-jobs">{me.role === "admin" ? "全部模組" : me.jobs.length ? me.jobs.join("、") : "待設定，請聯絡管理員"}</span>
          </Descriptions.Item>
          <Descriptions.Item label="登入方式">
            {isLdap ? <Tag color="blue">公司 AD 帳號</Tag> : <Tag>PDM 帳號</Tag>}
          </Descriptions.Item>
        </Descriptions>
        {isLdap ? (
          <Alert
            style={{ marginTop: 16 }}
            type="info"
            message="姓名、Email 與密碼由公司 AD 管理"
            description="改密碼請在 Windows 按 Ctrl+Alt+Del →「變更密碼」；資料有誤請洽 IT。"
          />
        ) : (
          !me.must_change_password && (
            <Form
              form={infoForm}
              layout="vertical"
              style={{ marginTop: 16 }}
              initialValues={{
                display_name: me.display_name,
                department: me.department,
                email: me.email,
              }}
            >
              <Form.Item name="display_name" label="姓名" rules={[{ required: true, message: "請輸入姓名" }]}>
                <Input />
              </Form.Item>
              <Form.Item name="department" label="單位">
                <Input placeholder="例：機構課" />
              </Form.Item>
              <Form.Item
                name="email"
                label="Email（選填）"
                extra="審核通知會寄到這裡；沒有個人信箱可以填單位信箱或留空，系統內通知照常收到"
                rules={[{ type: "email", message: "Email 格式不正確" }]}
              >
                <Input />
              </Form.Item>
              <Button onClick={saveInfo} loading={busy === "info"}>
                儲存資料
              </Button>
            </Form>
          )
        )}
      </Card>
      {!me.must_change_password && <LineCard />}
      {!isLdap && (
        <Card title="修改密碼">
          <Form form={pwForm} layout="vertical">
            <Form.Item
              name="old_password"
              label={me.must_change_password ? "目前的密碼（管理員給你的密碼）" : "目前的密碼"}
              rules={[{ required: true, message: "請輸入目前的密碼" }]}
            >
              <Input.Password autoComplete="current-password" />
            </Form.Item>
            <Form.Item
              name="new_password"
              label="新密碼"
              rules={[{ required: true, min: 8, message: "至少 8 個字元" }]}
            >
              <Input.Password autoComplete="new-password" />
            </Form.Item>
            <Form.Item
              name="confirm"
              label="再輸入一次新密碼"
              dependencies={["new_password"]}
              rules={[
                { required: true, message: "請再輸入一次" },
                ({ getFieldValue }) => ({
                  validator: async (_, v) => {
                    if (v && v !== getFieldValue("new_password")) throw new Error("兩次輸入的新密碼不一樣");
                  },
                }),
              ]}
            >
              <Input.Password autoComplete="new-password" />
            </Form.Item>
            <Button type="primary" onClick={changePassword} loading={busy === "pw"}>
              更新密碼
            </Button>
          </Form>
        </Card>
      )}
    </Space>
  );
}
