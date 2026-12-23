import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { CSS2DObject, CSS2DRenderer } from "three/examples/jsm/renderers/CSS2DRenderer.js";

/** P94：3D 檢視引擎（剖面、量測、組立樹、爆炸圖、標註圖釘、截圖）；React 元件只負責介面。 */

export type Axis = "x" | "y" | "z";
export type ViewPreset = "front" | "top" | "right" | "iso";
export interface ViewState {
  pos: number[];
  target: number[];
}
export interface PartNode {
  key: string;
  title: string;
  count: number;
  children?: PartNode[];
}
export interface Pick {
  point: THREE.Vector3;
  normal: THREE.Vector3 | null;
  mesh: THREE.Mesh;
  part: string;
}
export interface SectionState {
  axis: Axis;
  /** 0～1，模型外框範圍內的位置 */
  pos: number;
  flip: boolean;
}

const AXES: Record<Axis, THREE.Vector3> = { x: new THREE.Vector3(1, 0, 0), y: new THREE.Vector3(0, 1, 0), z: new THREE.Vector3(0, 0, 1) };
const PRESETS: Record<ViewPreset, THREE.Vector3> = {
  front: new THREE.Vector3(0, 0, 1),
  top: new THREE.Vector3(0, 1, 0.0001),
  right: new THREE.Vector3(1, 0, 0),
  iso: new THREE.Vector3(1, 0.8, 1.2).normalize(),
};

/** 節點顯示名稱：沒有名稱時往下找，都沒有就叫「未命名」 */
export function partName(o: THREE.Object3D): string {
  let x: THREE.Object3D | null = o;
  while (x) {
    if (x.name) return x.name;
    x = x.parent;
  }
  return "";
}

function meshesOf(o: THREE.Object3D): THREE.Mesh[] {
  const out: THREE.Mesh[] = [];
  o.traverse((x) => {
    if ((x as THREE.Mesh).isMesh && !x.userData.helper) out.push(x as THREE.Mesh);
  });
  return out;
}

function materials(m: THREE.Mesh): THREE.Material[] {
  return Array.isArray(m.material) ? m.material : [m.material];
}

export class Viewer3D {
  readonly renderer: THREE.WebGLRenderer;
  readonly labels: CSS2DRenderer;
  readonly scene = new THREE.Scene();
  readonly camera: THREE.PerspectiveCamera;
  readonly controls: OrbitControls;
  /** 模型都放在這裡 */
  readonly root = new THREE.Group();
  /** 量測線、圖釘等輔助物件 */
  readonly overlay = new THREE.Group();
  size = 1;
  center = new THREE.Vector3();
  box = new THREE.Box3();
  /** 每次重畫後呼叫（並排比對同步相機用） */
  onChange?: () => void;

  private mount: HTMLElement;
  private frame = 0;
  private ro: ResizeObserver;
  private sun = new THREE.DirectionalLight(0xffffff, 1.4);
  private fly: { p0: THREE.Vector3; p1: THREE.Vector3; t0: THREE.Vector3; t1: THREE.Vector3; start: number; dur: number } | null = null;
  private plane = new THREE.Plane();
  private section: SectionState | null = null;
  private cap: THREE.Mesh | null = null;
  private stencils: THREE.Mesh[] = [];
  private rest = new Map<THREE.Object3D, THREE.Vector3>();
  private highlighted: THREE.Mesh[] = [];
  private disposed = false;

  constructor(mount: HTMLElement) {
    this.mount = mount;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true, stencil: true });
    this.renderer.setPixelRatio(window.devicePixelRatio);
    this.renderer.setSize(mount.clientWidth, mount.clientHeight);
    this.renderer.localClippingEnabled = true;
    mount.appendChild(this.renderer.domElement);
    this.labels = new CSS2DRenderer();
    this.labels.setSize(mount.clientWidth, mount.clientHeight);
    Object.assign(this.labels.domElement.style, { position: "absolute", top: "0", left: "0", pointerEvents: "none" });
    mount.appendChild(this.labels.domElement);

    this.scene.background = new THREE.Color(0xf5f7fa);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x8899aa, 1.6), this.sun, this.root, this.overlay);
    this.camera = new THREE.PerspectiveCamera(45, mount.clientWidth / Math.max(1, mount.clientHeight), 0.01, 1e7);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(mount);
    const loop = () => {
      if (this.disposed) return;
      this.frame = requestAnimationFrame(loop);
      this.tick();
    };
    loop();
  }

  private tick() {
    if (this.fly) {
      const t = Math.min(1, (performance.now() - this.fly.start) / this.fly.dur);
      const e = t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2;
      this.camera.position.lerpVectors(this.fly.p0, this.fly.p1, e);
      this.controls.target.lerpVectors(this.fly.t0, this.fly.t1, e);
      if (t >= 1) this.fly = null;
    }
    this.controls.update();
    this.sun.position.copy(this.camera.position);
    this.renderer.render(this.scene, this.camera);
    this.labels.render(this.scene, this.camera);
    this.onChange?.();
  }

  resize() {
    const w = this.mount.clientWidth;
    const h = Math.max(1, this.mount.clientHeight);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
    this.labels.setSize(w, h);
  }

  /** 加入模型；第一個模型決定相機距離 */
  add(obj: THREE.Object3D, fit = true) {
    this.root.add(obj);
    obj.updateMatrixWorld(true);
    obj.traverse((o) => {
      if (!this.rest.has(o)) this.rest.set(o, o.position.clone());
    });
    this.measureBounds();
    if (fit) this.view("iso", false);
  }

  remove(obj: THREE.Object3D) {
    this.root.remove(obj);
    this.measureBounds();
  }

  private measureBounds() {
    this.box.setFromObject(this.root);
    if (this.box.isEmpty()) this.box.set(new THREE.Vector3(-1, -1, -1), new THREE.Vector3(1, 1, 1));
    this.size = this.box.getSize(new THREE.Vector3()).length() || 1;
    this.center = this.box.getCenter(new THREE.Vector3());
    this.camera.near = this.size / 1000;
    this.camera.far = this.size * 100;
    this.camera.updateProjectionMatrix();
  }

  // ---------------------------------------------------------------- 視角

  view(preset: ViewPreset, animate = true) {
    const pos = this.center.clone().add(PRESETS[preset].clone().normalize().multiplyScalar(this.size * 1.2));
    this.go(pos, this.center.clone(), animate);
  }

  getView(): ViewState {
    const r = (v: THREE.Vector3) => [v.x, v.y, v.z].map((x) => Math.round(x * 1000) / 1000);
    return { pos: r(this.camera.position), target: r(this.controls.target) };
  }

  setView(v: ViewState, animate = true) {
    this.go(new THREE.Vector3(...(v.pos as [number, number, number])), new THREE.Vector3(...(v.target as [number, number, number])), animate);
  }

  /** 相機移到能看清楚 point 的位置（保持目前方向） */
  focus(point: THREE.Vector3, dist = this.size * 0.5) {
    const dir = this.camera.position.clone().sub(this.controls.target).normalize();
    this.go(point.clone().add(dir.multiplyScalar(dist)), point.clone(), true);
  }

  private go(pos: THREE.Vector3, target: THREE.Vector3, animate: boolean) {
    if (!animate) {
      this.fly = null;
      this.camera.position.copy(pos);
      this.controls.target.copy(target);
      this.controls.update();
      return;
    }
    this.fly = { p0: this.camera.position.clone(), p1: pos, t0: this.controls.target.clone(), t1: target, start: performance.now(), dur: 450 };
  }

  /** 並排比對：跟另一個檢視器同步相機 */
  follow(other: Viewer3D) {
    this.camera.position.copy(other.camera.position);
    this.controls.target.copy(other.controls.target);
  }

  // ---------------------------------------------------------------- 外觀

  setWireframe(on: boolean) {
    for (const m of meshesOf(this.root)) for (const mat of materials(m)) (mat as THREE.MeshStandardMaterial).wireframe = on;
  }

  setOpacity(alpha: number) {
    for (const m of meshesOf(this.root))
      for (const mat of materials(m)) {
        mat.transparent = alpha < 1;
        mat.opacity = alpha;
        mat.depthWrite = alpha >= 1;
        mat.needsUpdate = true;
      }
  }

  // ---------------------------------------------------------------- 組立樹

  /** 組立結構：群組與零件；只有一個網格的群組當成一個零件 */
  tree(): PartNode[] {
    const node = (o: THREE.Object3D): PartNode | null => {
      const kids = o.children.filter((c) => !c.userData.helper);
      const meshes = meshesOf(o).length;
      if (!meshes) return null;
      const title = o.name || ((o as THREE.Mesh).isMesh ? "零件" : "未命名");
      if ((o as THREE.Mesh).isMesh || (kids.length === 1 && (kids[0] as THREE.Mesh).isMesh && !kids[0].children.some((c) => !c.userData.helper)))
        return { key: o.uuid, title, count: 1 };
      const children = kids.map(node).filter((x): x is PartNode => !!x);
      // 沒有名稱、只有一個子節點的群組直接往下展開
      if (!o.name && children.length === 1) return children[0];
      return { key: o.uuid, title, count: meshes, children };
    };
    const out: PartNode[] = [];
    for (const m of this.root.children) {
      const n = node(m);
      if (n) out.push(n);
    }
    return out;
  }

  object(key: string): THREE.Object3D | undefined {
    return this.root.getObjectByProperty("uuid", key);
  }

  setVisible(key: string, on: boolean) {
    const o = this.object(key);
    if (o) o.visible = on;
  }

  /** 選取零件時高亮（自發光） */
  highlight(key: string | null) {
    for (const m of this.highlighted) for (const mat of materials(m)) (mat as THREE.MeshStandardMaterial).emissive?.setHex(0x000000);
    this.highlighted = [];
    if (!key) return;
    const o = this.object(key);
    if (!o) return;
    this.highlighted = meshesOf(o);
    for (const m of this.highlighted) for (const mat of materials(m)) (mat as THREE.MeshStandardMaterial).emissive?.setHex(0x1d4ed8);
  }

  /** 物件外框尺寸（世界座標，目前爆炸位置） */
  dims(o: THREE.Object3D): number[] {
    const s = new THREE.Box3().setFromObject(o).getSize(new THREE.Vector3());
    return [s.x, s.y, s.z];
  }

  // ---------------------------------------------------------------- 爆炸圖

  /** factor 0～1；level=top 只拆第一層，all 拆到每個零件 */
  explode(factor: number, level: "top" | "all") {
    for (const [o, p] of this.rest) o.position.copy(p);
    this.root.updateMatrixWorld(true);
    if (factor <= 0) return;
    let nodes: THREE.Object3D[];
    if (level === "all") nodes = meshesOf(this.root);
    else {
      let top: THREE.Object3D = this.root;
      // 往下找第一個有多個子節點的層
      while (top.children.filter((c) => !c.userData.helper).length === 1) top = top.children.find((c) => !c.userData.helper)!;
      nodes = top.children.filter((c) => !c.userData.helper && meshesOf(c).length);
    }
    const centers = nodes.map((n) => new THREE.Box3().setFromObject(n).getCenter(new THREE.Vector3()));
    for (let i = 0; i < nodes.length; i++) {
      const n = nodes[i];
      const dir = centers[i].clone().sub(this.center);
      if (dir.lengthSq() < 1e-12) dir.set(0, 0, 0);
      const offset = dir.multiplyScalar(factor * 1.2);
      // 位移換算到父物件座標
      const parent = n.parent!;
      const inv = new THREE.Matrix4().copy(parent.matrixWorld).invert();
      const a = new THREE.Vector3().applyMatrix4(inv);
      const b = offset.clone().applyMatrix4(inv);
      n.position.add(b.sub(a));
      n.updateMatrixWorld(true);
    }
  }

  // ---------------------------------------------------------------- 剖面

  getSection() {
    return this.section;
  }

  setSection(s: SectionState | null) {
    this.section = s;
    this.clearSectionHelpers();
    const meshes = meshesOf(this.root);
    if (!s) {
      for (const m of meshes) {
        m.renderOrder = 0;
        for (const mat of materials(m)) {
          mat.clippingPlanes = null;
          mat.needsUpdate = true;
        }
      }
      return;
    }
    const n = AXES[s.axis].clone().multiplyScalar(s.flip ? 1 : -1);
    const lo = this.box.min[s.axis];
    const hi = this.box.max[s.axis];
    const c = lo + (hi - lo) * s.pos;
    // 保留 x ≤ c（反向則保留 x ≥ c）
    this.plane.set(n, s.flip ? -c : c);
    for (const m of meshes) {
      m.renderOrder = 6;
      for (const mat of materials(m)) {
        mat.clippingPlanes = [this.plane];
        mat.needsUpdate = true;
      }
      // 斷面：背面加一、正面減一，留下非零的地方就是實體內部
      for (const [side, op] of [
        [THREE.BackSide, THREE.IncrementWrapStencilOp],
        [THREE.FrontSide, THREE.DecrementWrapStencilOp],
      ] as const) {
        const mat = new THREE.MeshBasicMaterial({
          side,
          depthWrite: false,
          depthTest: false,
          colorWrite: false,
          stencilWrite: true,
          stencilFunc: THREE.AlwaysStencilFunc,
          stencilFail: op,
          stencilZFail: op,
          stencilZPass: op,
          clippingPlanes: [this.plane],
        });
        const st = new THREE.Mesh(m.geometry, mat);
        st.userData.helper = true;
        st.renderOrder = 1;
        st.raycast = () => undefined;
        m.add(st);
        this.stencils.push(st);
      }
    }
    const capMat = new THREE.MeshStandardMaterial({
      color: 0xd9822b,
      metalness: 0.1,
      roughness: 0.75,
      stencilWrite: true,
      stencilRef: 0,
      stencilFunc: THREE.NotEqualStencilFunc,
      stencilFail: THREE.ReplaceStencilOp,
      stencilZFail: THREE.ReplaceStencilOp,
      stencilZPass: THREE.ReplaceStencilOp,
      side: THREE.DoubleSide,
    });
    const cap = new THREE.Mesh(new THREE.PlaneGeometry(this.size * 4, this.size * 4), capMat);
    cap.userData.helper = true;
    cap.renderOrder = 1.1;
    cap.onAfterRender = (r) => r.clearStencil();
    const at = new THREE.Vector3();
    this.plane.coplanarPoint(at);
    cap.position.copy(at);
    cap.lookAt(at.clone().sub(this.plane.normal));
    cap.raycast = () => undefined;
    this.scene.add(cap);
    this.cap = cap;
  }

  private clearSectionHelpers() {
    for (const st of this.stencils) {
      st.parent?.remove(st);
      (st.material as THREE.Material).dispose();
    }
    this.stencils = [];
    if (this.cap) {
      this.scene.remove(this.cap);
      this.cap.geometry.dispose();
      (this.cap.material as THREE.Material).dispose();
      this.cap = null;
    }
  }

  // ---------------------------------------------------------------- 點選

  pick(clientX: number, clientY: number): Pick | null {
    const r = this.renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(ndc, this.camera);
    const visible = meshesOf(this.root).filter((m) => {
      let o: THREE.Object3D | null = m;
      while (o) {
        if (!o.visible) return false;
        o = o.parent;
      }
      return true;
    });
    for (const hit of ray.intersectObjects(visible, false)) {
      if (this.section && this.plane.distanceToPoint(hit.point) < 0) continue; // 被剖掉的部分
      const mesh = hit.object as THREE.Mesh;
      const normal = hit.face ? hit.face.normal.clone().transformDirection(mesh.matrixWorld) : null;
      if (normal && normal.dot(ray.ray.direction) > 0) normal.negate();
      return { point: hit.point.clone(), normal, mesh, part: partName(mesh) };
    }
    return null;
  }

  // ---------------------------------------------------------------- 輔助物件

  /** 加一個 HTML 標籤（量測值、圖釘）；tag 用來分批清除 */
  label(pos: THREE.Vector3, el: HTMLElement, tag: string): CSS2DObject {
    const o = new CSS2DObject(el);
    o.position.copy(pos);
    o.userData.tag = tag;
    this.overlay.add(o);
    return o;
  }

  line(a: THREE.Vector3, b: THREE.Vector3, tag: string, color = 0x1d4ed8) {
    const g = new THREE.BufferGeometry().setFromPoints([a, b]);
    const l = new THREE.Line(g, new THREE.LineBasicMaterial({ color, depthTest: false }));
    l.renderOrder = 10;
    l.userData.tag = tag;
    this.overlay.add(l);
  }

  dot(p: THREE.Vector3, tag: string, color = 0x1d4ed8) {
    const s = new THREE.Mesh(new THREE.SphereGeometry(this.size / 250, 12, 8), new THREE.MeshBasicMaterial({ color, depthTest: false }));
    s.position.copy(p);
    s.renderOrder = 10;
    s.userData.tag = tag;
    this.overlay.add(s);
  }

  clear(tag: string) {
    for (const o of [...this.overlay.children]) {
      if (o.userData.tag !== tag) continue;
      this.overlay.remove(o);
      if (o instanceof CSS2DObject) o.element.remove();
      const m = o as THREE.Mesh;
      m.geometry?.dispose();
      (m.material as THREE.Material | undefined)?.dispose?.();
    }
  }

  screenshot(): string {
    this.renderer.render(this.scene, this.camera);
    return this.renderer.domElement.toDataURL("image/png");
  }

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.frame);
    this.ro.disconnect();
    this.controls.dispose();
    this.clearSectionHelpers();
    for (const tag of new Set(this.overlay.children.map((o) => o.userData.tag as string))) this.clear(tag);
    this.root.traverse((o) => {
      const m = o as THREE.Mesh;
      if (!m.isMesh) return;
      m.geometry.dispose();
      for (const mat of materials(m)) mat.dispose();
    });
    this.renderer.dispose();
    this.renderer.domElement.remove();
    this.labels.domElement.remove();
  }
}
