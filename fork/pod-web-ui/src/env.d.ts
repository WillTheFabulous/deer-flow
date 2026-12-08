// esbuild 把 .css 当文本打进包里（loader: text），挂页面时塞进 Shadow DOM 的 <style>
declare module "*.css" {
  const text: string;
  export default text;
}
