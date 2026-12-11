# 独立桌面壳（可选，S7.5）

一个轻量的桌面包装：内嵌浏览器窗口指向本机运行的 ilour 实例，提供系统托盘与显式退出。它不引入任何第三方消息平台依赖，所有对话仍走本机服务的同源接口。

## 使用

1. 先启动服务（本机或 Docker）：

   ```bash
   uvicorn src.api.app:app --host 127.0.0.1 --port 8000
   ```

2. 安装并启动桌面壳：

   ```bash
   cd desktop
   npm install
   npm start
   ```

3. 若服务不在默认地址，用环境变量指定：`ILOUR_URL=http://127.0.0.1:9000/client npm start`。

## 说明

- 托盘图标为可选项：`tray.png` 缺失时应用仍可正常运行，仅不显示托盘。
- 关闭窗口默认隐藏到托盘；通过托盘菜单「退出」结束进程。
- 该壳非硬验收项；核心体验由 PWA（`/client`）承载，可安装到桌面或手机。
- `node_modules` 与 Electron 二进制不入库，仅提交配置与源码。
