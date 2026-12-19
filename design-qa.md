# avdanyu-viewer 界面核验

## 对照范围

- 视觉基准：本地 `../avdanyu-viewer.html`，以及用户提供的首页和作品详情参考截图。
- 实际页面：功能分支编译产物，通过仅监听本机的临时服务读取本地 SQLite，未连接 NAS 进行修改。
- 桌面详情：同一部作品，视口 1873 × 900 CSS px、设备像素比 2；按参考图截取顶部 1873 × 462 CSS px，得到 3746 × 924 像素截图。临时证据：`/private/tmp/avd-viewer-preview-check/compare-fullheight.jpg`、`/private/tmp/avd-viewer-preview-check/compare-detail-fullheight.jpg`。
- 桌面首页：937 CSS px 宽、设备像素比 2；按工具栏区域截取 1874 × 550 像素，对照用户首页参考图。临时证据：`/private/tmp/avd-viewer-preview-check/compare-home-injected.jpg`。
- 移动端：375 × 667 CSS px、设备像素比 1。临时证据：`/private/tmp/avd-viewer-preview-check/mobile-list.png`、`/private/tmp/avd-viewer-preview-check/mobile-drawer.png`。

## 核验与修复

- 字体与文字：沿用原版系统字体、标题层级、译文颜色和字段顺序；实际作品文字和图片来自用户本地数据。
- 布局与间距：对照原版 300px 最小海报列宽、3:2 卡片、14px 间隔、900px 抽屉和内边距；初次浏览器验证发现网格行压缩，已增加 `grid-auto-rows: max-content` 并复测。
- 筛选栏：首次同宽对照发现输入框偏宽，已按原版分别调整为 170px、128px 和 96px；参考图中的 LTX 筛选按约定暂不显示。
- 色彩：浅色与深色均使用原版配色；抽屉遮罩和强调色按原版调整。
- 封面：同作品对照确认使用真实封面；短视口曾出现两侧留白，已按图片原始宽高比和视口高度限制最大宽度。
- 有意差异：预告、LTX、收藏、看过和回收站尚未接入，因此不展示无效按钮；Miyabi 原有功能改由工具箱访问。
- 交互：Chrome 临时预览中通过默认入口、作品打开、Esc、遮罩关闭、滚动位置保持、演员作品、搜索清空、旧媒体库入口、主题切换、详情链接刷新、浏览器后退及 HTTP 复制回退检查。移动端分页未裁切，脚本异常数为 0。
- 剩余验证：以上为本机浏览器与本机 SQLite 的只读测试，绿联 NAS 实机、反向代理与 NAS 图片网络仍需部署后验证。截图和对照图为临时测试文件，不包含在镜像或提交中。

final result: passed
