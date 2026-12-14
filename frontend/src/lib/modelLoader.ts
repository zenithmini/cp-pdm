import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";
import { collectTriangles, type GeometrySignature, signatureFromTriangles } from "@/lib/geometry";

/** 在瀏覽器解析 STEP／STL／glTF（3D 預覽與 3D 相似件搜尋共用）。 */
interface OcctMesh {
  attributes: { position: { array: number[] }; normal?: { array: number[] } };
  index: { array: number[] };
  color?: [number, number, number];
}

export async function loadStep(buffer: ArrayBuffer): Promise<THREE.Object3D> {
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

export async function loadModel(buffer: ArrayBuffer, ext: string): Promise<THREE.Object3D> {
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


/** 3D 檔 → 外形特徵（檔案不上傳）。 */
export async function signatureFromFile(file: File): Promise<GeometrySignature> {
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  if (!["step", "stp", "stl", "glb", "gltf"].includes(ext)) throw new Error("只支援 STEP、STL、glTF（.glb）");
  const obj = await loadModel(await file.arrayBuffer(), ext === "stp" ? "step" : ext);
  const sig = signatureFromTriangles(collectTriangles(obj));
  if (!sig) throw new Error("模型沒有面，無法計算外形");
  return sig;
}
