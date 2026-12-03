/// <reference types="vite/client" />

// 告诉 TypeScript：导入的 .vue 文件可作为 Vue 组件使用。
declare module "*.vue" {
  import type { DefineComponent } from "vue";

  const component: DefineComponent<object, object, unknown>;
  export default component;
}
