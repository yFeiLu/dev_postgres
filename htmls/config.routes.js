/**
 * 前端路由配置
 * ---------------------------------------------------------------------
 * 所有页面与 FastAPI 接口路径统一在此维护, HTML 页面中不再硬编码路径。
 * 修改接口地址或端口时, 只需要修改本文件。
 */
window.NMOP_ROUTES = {
  // FastAPI 服务地址
  apiBase: "http://192.168.2.12:20088",

  // 超级管理员用户 ID
  // 仅用于前端展示控制; 必须与 apis/configs/postgres_server.yaml 中的 admin_user_id 保持一致
  adminUserId: 26,

  // 接口路径
  endpoints: {
    signin: "/signin",
    signup: "/signup",
    datasets: "/datasets",
    datasetsSearch: "/datasets/search",
    datasetsExport: "/datasets/export",
    downloadUpload: "/autoDown/upload",
    samples: "/samples",
    samplesExport: "/samples/export"
  },

  // 页面路径
  pages: {
    login: "login.html",
    dashboard: "dashboard.html",
    downloads: "downloads.html"
  }
};
