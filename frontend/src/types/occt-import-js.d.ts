declare module "occt-import-js" {
  interface OcctResult {
    success: boolean;
    meshes: unknown[];
    root?: unknown;
  }
  interface Occt {
    ReadStepFile(content: Uint8Array, params: unknown): OcctResult;
  }
  const occtimportjs: (options?: { locateFile?: (path: string) => string }) => Promise<Occt>;
  export default occtimportjs;
}
