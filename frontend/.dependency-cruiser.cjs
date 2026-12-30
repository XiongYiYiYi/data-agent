/** @type {import("dependency-cruiser").IConfiguration} */
module.exports = {
  forbidden: [
    {
      name: "features-not-to-app-shell",
      comment: "功能模块不能反向依赖应用入口",
      severity: "error",
      from: { path: "^src/features/" },
      to: { path: "^src/(App|main)\\.tsx$" },
    },
    {
      name: "api-not-to-ui",
      comment: "接口层不能依赖功能模块和应用入口",
      severity: "error",
      from: { path: "^src/api/" },
      to: { path: "^src/(features/|(App|main)\\.tsx$)" },
    },
    {
      name: "generated-api-is-leaf",
      comment: "生成的接口类型不能依赖手写代码",
      severity: "error",
      from: { path: "^src/api/generated/" },
      to: { path: "^src/", pathNot: "^src/api/generated/" },
    },
    {
      name: "no-cross-feature-imports",
      comment: "功能模块之间不互相导入",
      severity: "error",
      from: { path: "^src/features/([^/]+)/" },
      to: { path: "^src/features/", pathNot: "^src/features/$1/" },
    },
    {
      name: "no-circular",
      severity: "error",
      from: {},
      to: { circular: true },
    },
  ],
  options: {
    doNotFollow: { path: "node_modules" },
    tsPreCompilationDeps: true,
    tsConfig: { fileName: "tsconfig.app.json" },
  },
};
