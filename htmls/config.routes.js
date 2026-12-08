/**
 * 前端路由配置
 * ---------------------------------------------------------------------
 * 所有页面与 FastAPI 接口路径统一在此维护, HTML 页面中不再硬编码路径。
 * 修改接口地址或端口时, 只需要修改本文件。
 */
window.NMOP_ROUTES = {
  // FastAPI 服务地址
  apiBase: "http://192.168.2.12:20088",

  // 接口路径
  endpoints: {
    signin: "/signin",
    signup: "/signup",
    datasets: "/datasets",
    datasetsSearch: "/datasets/search"
  },

  // 页面路径
  pages: {
    login: "login.html",
    dashboard: "dashboard.html",
    downloads: "downloads.html"
  }
};
