"use client";

import { Alert, Spin } from "antd";
import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";
import { api } from "@/lib/api";
import { collectTriangles, signatureFromTriangles } from "@/lib/geometry";

/** 伺服器沒有這個檔案的外形特徵時，由瀏覽器計算後回寫（相似件搜尋用）；失敗不影響檢視 */
async function writeBackGeometry(geometryUrl: string, obj: THREE.Object3D) {
  try {
    const r = await api<{ exists: boolean }>(geometryUrl);
    if (r.exists) return;
    const sig = signatureFromTriangles(collectTriangles(obj));
    if (sig) await api(geometryUrl, { method: "PUT", json: sig });
  } catch {
    // 忽略
  }
}

interface OcctMesh {
  attributes: { position: { array: number[] }; normal?: { array: number[] } };
  index: { array: number[] };
  color?: [number, number, number];
}

async function loadStep(buffer: ArrayBuffer): Promise<THREE.Object3D> {
  const occtimportjs = (await import("occt-import-js")).default;
  const occt = await occtimportjs({ locateFile: () => "/occt-import-js.wasm" });
  const result = occt.ReadStepFile(new Uint8Array(buffer), null);
  if (!result.success) throw new Error("STEP 檔案解析失敗");
  const group = new THREE.Group();
  for (const m of result.meshes as OcctMesh[]) {
    const geom = new THREE.BufferGeometry();
    geom.setAttribute("position", new THREE.Float32BufferAttribute(m.attributes.position.array, 3));
    if (m.attributes.normal) geom.setAttribute("normal", new THREE.Float32BufferAttribute(m.attributes.normal.array, 3));
    else geom.computeVertexNormals();
    geom.setIndex(new THREE.Uint32BufferAttribute(Uint32Array.from(m.index.array), 1));
    const color = m.color ? new THREE.Color(m.color[0], m.color[1], m.color[2]) : new THREE.Color(0xb8c4d0);
    group.add(new THREE.Mesh(geom, new THREE.MeshStandardMaterial({ color, metalness: 0.2, roughness: 0.6, side: THREE.DoubleSide })));
  }
  return group;
}

async function loadModel(buffer: ArrayBuffer, ext: string): Promise<THREE.Object3D> {
  if (ext === "stl") {
    const geom = new STLLoader().parse(buffer);
    geom.computeVertexNormals();
    return new THREE.Mesh(geom, new THREE.MeshStandardMaterial({ color: 0xb8c4d0, metalness: 0.2, roughness: 0.6 }));
  }
  if (ext === "glb" || ext === "gltf") {
    const gltf = await new GLTFLoader().parseAsync(buffer, "");
    return gltf.scene;
  }
  return loadStep(buffer);
}

/** 在瀏覽器顯示 STEP / STL / glTF 3D 模型（拖曳旋轉、滾輪縮放、右鍵平移） */
export default function ModelViewer({
  url,
  ext,
  geometryUrl,
  fallback,
}: {
  url: string;
  ext: string;
  geometryUrl?: string;
  fallback?: { url: string; ext: string };
}) {
  const fallbackUrl = fallback?.url;
  const fallbackExt = fallback?.ext;
  const mountRef = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");

  useEffect(() => {
    const mount = mountRef.current!;
    let disposed = false;
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(window.devicePixelRatio);
    renderer.setSize(mount.clientWidth, mount.clientHeight);
    mount.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xf5f7fa);
    scene.add(new THREE.HemisphereLight(0xffffff, 0x8899aa, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.4);
    scene.add(sun);

    const camera = new THREE.PerspectiveCamera(45, mount.clientWidth / mount.clientHeight, 0.01, 1e7);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;

    let frame = 0;
    const animate = () => {
      frame = requestAnimationFrame(animate);
      controls.update();
      sun.position.copy(camera.position);
      renderer.render(scene, camera);
    };

    const onResize = () => {
      camera.aspect = mount.clientWidth / mount.clientHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(mount.clientWidth, mount.clientHeight);
    };
    const ro = new ResizeObserver(onResize);
    ro.observe(mount);

    (async () => {
      try {
        const fetchModel = async (u: string, x: string) => {
          const res = await fetch(u);
          if (!res.ok) throw new Error(`下載失敗（${res.status}）`);
          return loadModel(await res.arrayBuffer(), x);
        };
        let obj: THREE.Object3D;
        try {
          obj = await fetchModel(url, ext);
        } catch (e) {
          if (!fallbackUrl || !fallbackExt) throw e;
          obj = await fetchModel(fallbackUrl, fallbackExt); // 例如 STEP 解析失敗時改用 CAD Worker 轉出的 STL
        }
        if (disposed) return;
        scene.add(obj);
        // 依模型大小調整相機
        const box = new THREE.Box3().setFromObject(obj);
        const size = box.getSize(new THREE.Vector3()).length() || 1;
        const center = box.getCenter(new THREE.Vector3());
        controls.target.copy(center);
        camera.near = size / 1000;
        camera.far = size * 100;
        camera.position.copy(center).add(new THREE.Vector3(1, 0.8, 1.2).normalize().multiplyScalar(size * 1.2));
        camera.updateProjectionMatrix();
        setStatus("ready");
        animate();
        if (geometryUrl && ext !== "stl") writeBackGeometry(geometryUrl, obj);
      } catch (e) {
        if (!disposed) {
          setError((e as Error).message);
          setStatus("error");
        }
      }
    })();

    return () => {
      disposed = true;
      cancelAnimationFrame(frame);
      ro.disconnect();
      controls.dispose();
      renderer.dispose();
      mount.removeChild(renderer.domElement);
    };
  }, [url, ext, geometryUrl, fallbackUrl, fallbackExt]);

  return (
    <div style={{ position: "relative", width: "100%", height: 520, border: "1px solid #f0f0f0", borderRadius: 6 }}>
      <div ref={mountRef} style={{ width: "100%", height: "100%" }} />
      {status === "loading" && (
        <div style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center" }}>
          <Spin tip="載入 3D 模型中…">
            <div style={{ width: 160 }} />
          </Spin>
        </div>
      )}
      {status === "error" && (
        <div style={{ position: "absolute", inset: 16 }}>
          <Alert type="error" message="無法顯示 3D 模型" description={error} />
        </div>
      )}
    </div>
  );
}
