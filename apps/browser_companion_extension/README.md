# 职业代理浏览器伴侣

这是一个独立的 Chrome Manifest V3 扩展。当前版本只观察用户已经打开的 BOSS 页面：

- 读取当前可见岗位摘要；
- 只识别求职者端页面，招聘方页面不进入本工作区；
- 被动读取用户已经打开的岗位详情和JD；
- 从同页公司链接或岗位结构化数据中读取公司主页URL，作为跨岗位稳定公司身份；
- 识别用户已经打开的公司主页和公司简介；
- 观察聊天列表中的未读标记变化；
- 将摘要保存在 `chrome.storage.local`；
- 不刷新页面、不滚动、不点击、不填写、不发送；
- 不使用 `fetch`、`XMLHttpRequest` 或 `WebSocket` 主动访问任何网络服务。

## 本地安装

1. 打开 Chrome 的“扩展程序”页面：`chrome://extensions/`。
2. 打开右上角“开发者模式”。
3. 点击“加载已解压的扩展程序”。
4. 选择本目录：`apps/browser_companion_extension`。
5. 正常打开一个 BOSS 页面，再点击工具栏中的“职业代理浏览器伴侣”。

源代码更新后，在 `chrome://extensions/` 点击一次“更新”，再刷新BOSS页面。当前版本为 `0.4.0`。该版本已移除招聘方页面适配器，只保留求职者端岗位、公司和沟通观察。版本 `0.2.7` 修复服务工作线程仍把岗位截断为20条的问题，并按“关键词+城市+筛选条件+岗位链接”累计合并滚动过程中出现过的岗位；切换搜索条件会建立新会话，不会混入上一组结果。单次页面快照最多读取100条，同一搜索会话最多累计300条。后台只读采集器支持最多6次有界滚动加载，并提供自动化专业9类方向、27个关键词的串行广域检索计划。扩展本身仍不主动滚动、刷新或请求BOSS。收藏、关注、投递、联系招聘者仍只有本地模拟动作预检，不会点击页面。

当前版本通过 Chrome Native Messaging 连接本机Python宿主，不开放本地HTTP端口。Native Messaging宿主只接收经过白名单和长度限制的结构化事件。

模拟发送链路默认锁定：

- Python动作队列只允许创建 `dry_run`；
- 扩展只检查当前联系人、输入框和发送按钮是否唯一；
- 模拟预检不填写输入框、不点击发送；
- 真实发送构建开关固定为关闭；
- 宿主与扩展都明确返回 `liveSendEnabled: false`。

岗位操作链路也默认锁定：

- 本机动作队列只接受 `dry_run`；
- 可预检 `open_job`、`favorite_job`、`follow_company`、`submit_application`、`contact_hr`；
- 页面必须与目标岗位URL一致，并出现预期公司和岗位名称；
- 动作按钮必须唯一且文字语义匹配；
- 预检只回传证据，不进行DOM写入、导航或点击。

本地扩展固定ID：`japcaioacdpmcmnaigfbgejdlgdhnece`。

## 模块边界

- `src/adapters/`：每个平台一个只读 DOM 适配器。
- `src/content_observer.js`：通用页面变化监听和去重。
- `src/service_worker.js`：输入校验、本地存储和未读角标。
- `src/action_preflight.js`：模拟发送预检和真实发送构建锁。
- `src/job_action_preflight.js`：岗位动作目标核验、唯一按钮预检和真实点击构建锁。
- `popup/`：中文状态界面。
- `tests/validate_extension.mjs`：权限、结构和无主动网络请求检查。
- `tests/validate_boss_detail_snapshot.mjs`：岗位详情和JD被动快照检查。
- `tests/validate_snapshot_sanitizer.mjs`：详情、JD和公司主页跨进程快照检查。

## 0.2.9 公司稳定身份

- 岗位卡片优先读取卡片内真实公司主页链接。
- 岗位详情读取同页公司链接；页面没有链接时，回退到 `JobPosting.hiringOrganization.url`。
- 只保留 `https://www.zhipin.com/` 下的公司主页路径，并移除查询参数和锚点；站外URL和非公司路径会被清空。
- 后续滚动快照缺少公司链接时，不会用空值覆盖同一岗位已经采集到的 `companyUrl`。
- 全过程只读取当前页面DOM和页面已有结构化数据，不新增网络请求、导航或点击。

## 0.2.8 派发协议

- 扩展只接收带一次性派发令牌和租约的 `dry_run` 动作。
- 收到动作后先发送严格绑定的 ACK，再进行只读 DOM 预检。
- ACK 和预检都绑定动作标识、平台、动作类型与派发令牌；缺少任一字段都不会继续。
- 派发令牌只用于与本机宿主核对，不写入 `chrome.storage.local` 的预检历史。
- 旧式任意 64 位十六进制授权令牌已明确失效；未来真实执行必须使用宿主授权账本签发并校验的结构化 grant，绑定草稿/消息摘要、岗位或会话、收件人、动作、过期时间与 nonce。在账本和签名校验实现前始终失败关闭。
- `LIVE_SEND_BUILD_ENABLED` 与 `LIVE_JOB_ACTION_BUILD_ENABLED` 仍固定为 `false`，不会填入、点击、发送或投递。
