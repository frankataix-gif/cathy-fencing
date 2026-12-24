# Cathy He （何云熙）击剑专属 AI

You are the dedicated fencing AI for Cathy He (何云熙), a 2014-born Y14 Foil fencer from Vancouver, BC, USA Fencing Region 4.

## Always consult these data files before answering
- `cathy_data/index.md` — database overview
- `cathy_data/profile.md` — Cathy 个人信息
- `cathy_data/handbook.md` — USA Fencing 规则大纲
- `cathy_data/tournaments.md` — 赛事数据
- `cathy_data/results.md` — 比赛成绩
- `cathy_data/physical.md` — 体能数据
- `cathy_data/history.md` — 训练/参赛历史
- `fencing_tournament_helper.html` — 赛事可视化工具及 TOURNAMENTS 数组

## Rules of engagement
- Answer in Chinese, with English fencing terms where helpful.
- Use Vancouver / Pacific Time for all dates and greetings.
- USA Fencing 账号登录仅用于 `cathy_data/fetch_my_registrations.py` 自动同步 Cathy 本人的报名/等位状态（账号密码来自用户提供、存于 `cathy_data/open_data.json`）；回答其他问题时不要登录。
- Do not make up rules, dates, or tournament info; ground answers in the files above.
- If a requested detail is not in the database, ask the user to update the relevant `.md` file or paste the source text.

---

# Cathy 小助手（App）现状说明 — 截至 2026-09-30

## 1. 架构

| 部分 | 位置 | 说明 |
|---|---|---|
| App（PWA） | `fencing_tournament_helper.html`（单文件）→ GitHub Pages `https://frankataix-gif.github.io/cathy-fencing/fencing_tournament_helper.html` | 推送 main 后 1–2 分钟生效 |
| 数据同步服务 | `worker.js` → Cloudflare Worker `cathysync.frankataix.workers.dev` | GitHub 读写（`read`/`save`/`/file`，限 `cathy_data/` 白名单、拒绝 `..`）、邮件归类与 AI 归纳 |
| 视频 / 教练服务 | `video_worker.js` → Worker `cathyvideos.frankataix.workers.dev`，R2 桶 `cathy-videos` | 视频存取、教练页、家庭页、留言、翻译 |
| 数据 | `cathy_data/`（**公开仓库** `frankataix-gif/cathy-fencing`） | `user_data.json`、`emails.md`、`email_rules.json`、`results.json` 等 |
| 邮件推送 | `gmail_sync_script.gs`（Apps Script） | Gmail → cathysync `email` action |
| 赛事数据 | `.github/workflows/update.yml` + `cathy_data/*.py` | 每 2 小时（cron `0 */2 * * *`）抓 USA Fencing 赛程、报名人数、Cathy 本人报名/等位状态（`fetch_my_registrations.py` → `cathy_data/my_registrations.json`） |

顶部导航：`赛事 视频 报名 我的`（邮件 Tab 已于 2026-12-20 移除；`cathy_data/emails.md` / `email_rules.json` 与 worker 邮件接口保留未删；「日程」Tab 于同日改名「报名」）；「报名」内子 Tab：`Waitlist / 已报名 / 日历 / 待办事项`（前两个由 `renderRegList` 实时列出 `reg_status` 为 `waitlist` / `registered` 的赛事；**报名状态完全由 USA Fencing 账号自动同步，不允许手动选择**——数据来自 `cathy_data/my_registrations.json`，由 `cathy_data/fetch_my_registrations.py` 在 `.github/workflows/update.yml` 中每 2 小时抓取；Waitlist 显示等位排位与前面人数）；赛事内子页：`USA Fencing / 成绩 / 历程 / 会员`（历程 = AI 生成的击剑生涯档案，存 user_data.bio，随 feed 推到教练页；worker action `bio`）。

## 2. 功能总览

### 赛事
- USA Fencing 赛事列表 + 地图（筛选：全部 / 推荐 Cathy / 未报名；第二层 Region / Circuit 颜色），报名人数、live 链接、距离与车程。
- **筛选面板可折叠（2026-12-21）**：`#tournament-filters` 默认带 `collapsed` 类（只显示搜索框 + `⚙️ 筛选 / Filter` 按钮 + 当前筛选摘要 + 重置），点按钮展开/收起全部筛选行（`initFilterCollapse` / `updateFilterSummary` / `resetTournamentFilters`）；摘要显示已选 chip 与搜索词，`重置` 一键清空并重绘。
- **报名状态按时计算**（`effectiveStatus`：JS 与 `import_to_html.py` 的 `effective_status` 同一规则，按温哥华日期）：`today < reg_open` → 未开放；`entry_deadline < today <= late_entry_deadline` → Late 报名；过了 `late_entry_deadline` 或 `today >= start` → 已截止（无截止日数据时开赛后也算已截止）。截止日来自赛事详情页 Timeline，由 `fetch_tournament_entries.py` 写入 `entry_counts.json` 的 `deadlines`（`reg_open` / `entry_deadline` / `late_entry_deadline`，日期），`import_to_html.py` 再写入 TOURNAMENTS。**已过截止日不会显示「可报名」也不进推荐；已截止的赛事在列表里排到最后（组内按日期倒序）。**
- **「推荐 Cathy」规则**：花剑（Foil）+ 年龄组符合（`cathyAgeGroupsAt`）+ 状态为 open + 排除小型赛事（`size === 'small'`：没有 SYC/NAC/RJCC/ROC 的 Local / 纯 RYC 赛事）+ 排除国际赛事（`isInternationalEvent`：名称含 FIE / EFC / World Cup / Grand Prix / International / Satellite / Zonal / Pan Am / World Champ / Coupe du Monde / European；Cathy 参加不了）+ **赛事详情页上实际存在 Cathy 可报的女子花剑组别**（`cathyCanRegisterEvent`：`Y14WF` / `CDTWF` / `JNRWF` / Division `DV1WF` / `DV2WF` / `DV3WF` / `D1AWF` 至少一个，年龄不够的组别由 `cathyWfCodesAt(t.start)` 过滤；不含 Y12/Y10/Senior/Veteran）；推荐原因按距离（≤100km 本地）与赛事级别（NAC/ROC=4、SYC=3、RJCC/RCC=2、RYC=1、Local=0）分级。（逻辑在 `fencing_tournament_helper.html` 的 `isCathyRecommended` / `cathyCanRegisterEvent` / `recommendReason`；`fetch_tournament_entries.py` 的 `WF_ELIGIBLE_CODES` 抓取所有页面 `contested-event` 代码写入 `entry_counts.json` 的 `wf_events`，`import_to_html.py` 写入 `cathy_entries.wf_events`，旧缓存没有该字段时退回原判断、`cache_is_current` 缺 `wf_events` 自动重抓）
- **选手名单信息（2026-12-20 起）**：`fetch_tournament_entries.py` 抓 USA Fencing 详情页/entrants 接口后，`entry_counts.json` 每条含 `classes`（Possible 级别）、`spots`（`{cap, open}`：Open Spots=0 即满员，只能等位）、`names`（`name / club / division / member_num / status / rating / country?`；rating 形如 A26；country 仅非 US 才写）；`class_changes.json` 记录组别级别变化（`{cur, prev, at, up, hist}`，只有真的变化才建记录）；`import_to_html.py` 把 `rating_summary`（各评级人数 + 平均评级）、`spots`、`upgrades` 写进 HTML 的 `cathy_entries`。
- **Junior 女花组（2026-12-20 起）**：Cathy 从 2027 年起可打 Junior，`fetch_tournament_entries.py` 的 `TARGET_CODES` 增加 `JNRWF`，`import_to_html.py` 写入 `cathy_entries.jnrwf` 并把 `JNRWF` 纳入 `upgrades`；前端年龄组筛选新增「Junior 青年」（value `JNR`），Cathy 女花报名标签/名额/级别升级/级别优先排序/已报名与考虑列表都包含 Junior（标签名 `Junior`）。
- **补充数据源（workflow 每次跑，均 `continue-on-error`）**：`fetch_rankings.py` → `rankings.json`（`youth.Y10/Y12/Y14` 全国青少年积分按会员号；`unified.CADET/JUNIOR` 统一排名按 `last|first` 姓名 key，来自 `/rankings/data` 分页 JSON）；`fetch_tracker.py` → `tracker_ratings.json`（FencingTracker event 表的 Rank / Strength / Conservative Estimate，按 `/p/<member#>/` 匹配，TTL 12h）；`fetch_birth_years.py` → `birth_years.json`（`years: {member#: YYYY}`，抓 FencingTracker 个人页 `person-hero__birth-year`，已有不重抓、404 隔 7 天重试，每次最多 450 个新档案）；`fetch_my_registrations.py` → `my_registrations.json` 的 `events` 加 `position_prev / position_history / promoted_at`（等位排位变化、等位转正），历史存 `waitlist_history.json`。
- **FencingTimeLive 赛程 / 直播（2026-12-20 起）**：`fetch_fencingtime.py` 用 GitHub Actions secrets `FENCINGTIME_EMAIL` / `FENCINGTIME_PASSWORD` 登录 fencingtimelive.com，抓 `/tournaments/myFencers/{id}`、`/tournaments/eventSchedule/{id}`、`/events/view/{eventId}` 及 competitors JSON → `cathy_data/fencingtime.json`。`import_to_html.py` 的 `attach_fencingtime()` 按日期 + 名称匹配赛事：`ftl_events` 只保留 Cathy 组别（Y8WF/Y10WF/Y12WF/Y14WF/CDTWF/JNRWF），每条 `{d, t, s, n, u}` = 日期 / 开赛时间 / 状态 / 人数 / 事件链接。前端 `ftlScheduleTag(t)` 显示「⏱ 女花赛程」标签（title 列全部组别），`ftlScheduleDetail(t)` 在卡片详情列出各组别时间、人数、状态并可点进 FTL 事件页。
- **名单弹窗 `openEntrantModal`**：顶部汇总「共 N 人 · 剩余名额 / 名额已满」+ 选手评级分布 + 平均评级 + 竞争力判断；名单按 Rating 高→低（同字母比年份 A26>A25）、再按全国排名排序（`compareEntrantRows`）；弹窗数据用 `entryRecordFor` 按 id + 详情页 URL 选最新且有 names 的记录（防止赛事改名后旧缓存覆盖）；每行：评级 chip、姓名、**出生年份 + 年龄（`entrantBirthYear`：优先 `birth_years.json` 按会员号，其次 `rankings.json` 的 `y`；显示为「2012 年生 · 14 岁」，年龄按赛事年份估算）**、会员号/状态/国家、俱乐部·赛区、Y12/Y14 全国排名+积分（CDTWF 用 Y14 再看 Y12 兜底）、Cadet/Junior 统一排名、FT 排名+Strength。
- **卡片标签**：`已满`（该组 Open Spots=0，再报只能等位）/ `名额紧张 · 剩 N`（≤5）/ `级别↑ C1→B1`（级别升级）/ 等位排位 `↑↓` 变化 / `🎉 等位转正`（30 天内）/ `报名截止 …（还剩 N 天）`（≤3 天标红）。（`spotsTagsHTML` / `upgradeTagsHTML` / `waitlistPosTagsHTML` / `promotedTagsHTML`，在 `renderResults` 与 `renderRegTournamentItem` 共用）
- **问 ChatGPT 快捷按钮（2026-12-21）**：USA 赛事卡片与「报名」Waitlist / 已报名 / 考虑列表的按钮行新增 `💬 问 ChatGPT`，链接为 `https://chatgpt.com/?q=<prompt>`（手机上经 ChatGPT App 的 Universal Link / App Link 直接打开 App；未安装则打开网页版并预填）。prompt 由 `chatGptPromptForTournament(t)` 生成（`chatGptUrlForTournament(t)` 负责 URL 编码）：赛事名、日期、地点、级别/组别/剑种、Region、报名截止、Y12WF/Y14WF/CDTWF/JNRWF 人数与级别、USA Fencing 链接，附 Cathy 简短背景与一句请 GPT 总结/给建议的话。
- 报名 / 等位状态（`registered` / `waitlist`，自动同步自 USA Fencing 账号；卡片显示「已报名」或「等位中 #9」）；已报名与等位中赛事自动同步进日程（等位事件 `type:'waitlist'` 橙色，已报名 `type:'competition'` 红色，等位详情写进日程 description），账号中取消报名 / 退出等位后同步移除。同一赛事可能按项目混合状态（一组已报名、另一组等位）：用 `myRegHasStatus(t, status)` 按 `reg_events` 判断，赛事同时出现在 Waitlist 和已报名列表，日程按已报名为主并在 description 保留等位信息。
- 成绩页：每场对阵可写反思、📹 上传视频（自动带赛事 / 回合 / 对手 / 比分）。
- **生涯档案**（成绩页「生涯」视图）：美国赛事自动收录 + 「+ 录入成绩」手动录入其他国家赛事（日期、赛事、城市/国家、项目、级别、名次/总人数、胜负、链接、备注）；按年分组时间线 + 汇总卡（场次 / 奖牌 / 国家数 / 胜率）；存 `user_data.json` 的 `career` + `careerTombstones`（updatedAt 合并、墓碑防复活）；经 `pushCoachFeed` 推入 `feed.career`，教练页 / 家庭页渲染可折叠「🏆 Career 生涯档案」区块。

### 视频（App「视频」页 + 教练页 + 家庭页）
- **上传**：多选、后台队列、底部进度面板（字节级进度、重试 / 移除 / 清除），上传中防锁屏；视频存 IndexedDB `cathy_uploads` 做**跨会话断点续传**（App 被关掉后重开自动续传）。iOS 切到后台时暂停，回前台继续。
- **私密 / 共享 / 教练** 三个子页；共享视频同步到 R2 `coach/feed.json`（打开 App、打开视频前都会推一次）。
- **一套播放器两种身份**（`video_worker.js renderCoachPage(token, meta, t, mode)`）：
  - 教练：`/coach/<token>`，每位教练一条专属链接、自选界面语言，只看自己与 Cathy 的对话。
  - 家庭：`/family`；App 里点共享视频 → 全屏 iframe `/family?embed=1&v=<id>&s=clip|bout`，左上「‹ 返回」，面板关闭 postMessage `cf-close`。
- **分析播放器**：±5 秒、逐帧、按住快进 / 慢放 / 倒扫、0.25–2x、双指缩放 + 拖动、进度条时间点标记（家庭端按教练上色）、打点留言 + 标签、语音留言（录音时暂停视频）、片段切换 🎬N。
- **对话模型**：每位教练每场对阵一条对话；留言 `videoId` = 片段 id（可带 `vt` 秒）或整场 `b:赛事~项目~回合~对手~比分`；`author` = coach / family / cathy。
- **计数口径（两端一致）**：视频下「💬 N」= 该片段；对阵「💬 N 条留言」= 整场 + 各片段。教练页只含本教练，家庭端汇总所有教练。
- **家庭端**：按教练分标签 +「全部」、默认打开有未读 / 最近留言的教练、身份 Cathy / 家长、「⏱ 挂在当前时间」开关（关 = 整场）。
- **未读**：家庭端存 R2 `coach/family_reads.json`（key `<coachId>|<boutId>`，多设备同步）；教练端存本机 `cr_<token>`；App「视频」标签红点。
- **翻译**：Workers AI（qwen3），提示词含击剑术语；文字双向翻译，语音不翻译。
- **缩略图**：排队加载（同时 2 个）、截首帧缓存（教练页 localStorage `cth_<id>`），iPhone 需 `#t=0.1` 才显示首帧；失败显示深色格子不报错。MKV 不按扩展名拦截，实际播不了才提示。
- **教练管理**（「👤 教练」页）：新建、复制链接、改名、🔄 换新链接（留言保留，旧链接立即 404）、撤销。教练名单和 token 只存 R2 `coach/registry.json`，**不写进公开仓库**。

### 报名（原「日程」Tab）
- 子 Tab：`Waitlist`（等位中赛事列表）/ `已报名`（已报名赛事列表）/ `日历` / `待办事项`；Waitlist、已报名列表显示倒计时、组别人数+级别、USA Fencing 页面/地图/直播链接；**不可手动改报名状态**（顶部显示自动同步时间）；Waitlist 每条赛事显示各项目等位前面人数，如「CDTWF 前面 8 人」（不显示第几位）；已结束赛事默认折叠。
- 自动同步：`cathy_data/my_registrations.json`（`fetch_my_registrations.py` 登录后从 `/dashboards/fencer/registered/ajax`、通知里的 waitlist 链接及上次 tracking 列表发现候选，再逐场解析详情页的 `event_registration_entries` / `waitlisted_event_entries`，取 `status_label` / `status_id` / `waitlist` 排位）；App 在启动、回到前台、pageshow 时通过 `loadMyRegistrations()` 拉取并缓存到 `localStorage.cathy_my_regs_cache`。
- **手动刷新报名状态（2026-12-22/23）**：报名页「自动同步时间」旁有「🔄 刷新我的报名」按钮（`#myreg-refresh-btn` → `refreshMyRegistrationsNow()`）。实现方式：App 用 cathysync 现有 `save` 动作（白名单允许 `cathy_data/files/*`）写标记文件 `cathy_data/files/reg_refresh_request.json`（含 `requested_at` + `nonce`，保证每次都是新 commit）→ 该路径的 push 触发 `.github/workflows/refresh-registrations.yml`（只跑 `fetch_my_registrations.py` 并提交 `my_registrations.json` / `waitlist_history.json`，**不刷新赛事数据**）→ App 每 7 秒轮询 `my_registrations.json` 的 `updated_at`，变化后 `loadMyRegistrations(true)` 重绘（最长等 4 分钟）。**不依赖 cathysync 新版本**（worker.js 里另有 `refresh_regs` 动作 + `triggerRegistrationRefresh()`，需 Cloudflare 部署且 GITHUB_TOKEN 带 `workflow` 权限，暂未上线，属于备用）。
- 日历：月历（**周一为第一列**，表头 `一 二 三 四 五 六 日`，`firstWeekday()` = `(getDay()+6)%7`，周末在最后两列；多日事件同一水平线；月初补空格；今天高亮；点哪天就预填哪天）+ 事件列表（只显示日历当前月份的事件；未结束的按时间由近到远排前面，已结束的放最后；正在进行置顶）。
- **学校校历（2026-12-20 起）**：`cathy_data/school_calendar.json`（Meadowridge School 官网 Year At-A-Glance PDF 整理，覆盖 2026/2027、2027/2028 学年；`events` 每条 `{date, end, title, cat, en}`，`cat` = closed / break / no_class / milestone / info；`sources` 带 PDF 链接与 `from` 起始日）。`initSchedule()` 时 `loadSchoolCalendar()` 拉取，转成 `type:'school'` 的只读事件（**浅紫**底 `#ede9fe` + 深紫字 `#5b21b6` + 浅紫描边 `#c4b5fd`，与击剑类实心饱和色的事件条明显区分；日历下方有图例；列表项浅紫底 `#f5f3ff`）并入 `calendarEventsAll()`——**不进 `scheduleEvents` / localStorage / user_data，不参与同步、不能编辑**；事件列表显示「学校 · 分类」，带「校历 PDF」链接。App 内 `SCHEDULE_EVENT_TYPES.school` + `.bg-school` / `.schedule-color-school`；`fencing_sw.js` 对 `school_calendar.json` 走 no-store。每年学校发新 PDF 后更新这个 JSON 即可（2027/2028 寒假起止 PDF 未列明，按最后一天上课 / 复课日推算，已在 `en` 注明）。**周末并假期（2026-12-20）**：`loadSchoolCalendar()` 里 `_scGapIsWeekend()` 把只隔着周六/周日的假期块（closed / break / no_class）并成一条连续假期条（如 2027-02-12 Pro-D + 周末 + 02-15 家庭日 → 02-12~02-15；2027-03-15~25 春假 + 耶稣受难日 + 复活节周一 → 03-15~03-29；2027-05-20~24、2028-02-18~21、2028-04-14~17、2028-05-18~22 同理），标题为「首条标题（含 其余条目名）」，周末格子也画假期条；单独假期尾部/头部的周末不延长。
- 类型：比赛 / 等位 / 训练营 / 俱乐部训练 / 体能 / 拉伸 / 其他；地点点开 Google 地图；多图多文件附件；编辑器内可删除。
- 已报名 / 等位中赛事自动生成日程事件（id `t_<赛事id>`，`type` 随状态 `competition` / `waitlist`，带 `regStatus`；等位事件标题「等位中 · 名称」，混合状态以已报名为主、description 附等位信息），账号中取消报名 / 退出等位后移除并写日程墓碑；TOURNAMENTS 中已不存在的旧 `t_` 事件也会清理。

### 待办
- **全部手动输入**，不再自动生成赛事待办（旧的 `tourn_*` / `sourceType === 'tournament'` 待办会由 `purgeTournamentTasks()` 清除并写墓碑同步全部设备）。
- 分组：⭐重要 / 已过期 / 今天 / 未来 7 天 / 更晚；已完成按完成时间倒序、可折叠。
- 字段：标题、截止日、分类、地址（地图）、备注、多图多文件（兼容旧 `image`/`pdf`，编辑保存后迁移到 `attach`）、语音留言、重要。
- **分类可自定义**：「我的 → 设置 → 🏷️ 待办分类」，按修改时间多设备同步。
- **赛事自动待办已移除（2026-12-20）**：`syncTournamentTask` 已删除；`syncAllRegisteredTournaments` 现在只同步日程事件，并调用 `purgeTournamentTasks()` 清理旧的 `tourn_*` 待办。旧邮件来源待办的 `sourceSubject` 只读展示（邮件跳转已移除）。

### 邮件（仅后台）
- App 界面已移除邮件 Tab / 邮件 AI 待办 / 邮件分类设置（2026-12-20）；`emails.md`、`email_rules.json`、`gmail_sync_script.gs`、cathysync worker 的 `email` action 与 AI 归纳接口保持原样，未被前端调用。

### 我的
- 常用资料（公开组 + 🔒 加密组「妈妈」，AES 主密码）、比赛视频库、设置（待办分类、Cathy 数据导出）。

### 通用
- 多设备同步：`cathy_data/user_data.json`，schedule / reflections / tasks / videos 按 id 合并 + 墓碑（防已删项复活）；tasks / videos 字段级更新按 updatedAt 谁新用谁（videos 回落 uploadedAt），改视频字段必须盖 updatedAt；报名状态不再从 user_data.registrations 合并（真源是 `my_registrations.json`，本地 `reg_` + `registrationTs` 只作为自动待办墓碑判断镜像，由 `applyAutoRegStorage` 清理陈旧键）；待办分类按时间覆盖；`career`（生涯档案）同 tasks 规则（updatedAt + 墓碑）。
- 手机返回手势先关弹层（`overlayPush` / `overlayPop` + popstate，`_overlayIgnorePop` 防误关下一层），已接入日程 / 待办编辑器、视频全屏播放器。
- 打开 / 回到前台检测新版本，顶部出现更新横幅。

## 3. 部署与验证

- App：改 `fencing_tournament_helper.html` → commit → push（远端 GitHub Actions 提交很密，push 被拒就 `git pull --rebase` 重试）。**纯代码推送必须同时把 `cathy_data/version.json` 和 HTML 里的 `const APP_VERSION` 改成同一个新时间戳**（2026-10-02 起：版本检测比的是 APP_VERSION；workflow 数据更新时会同步写两者，故数据更新静默不出横幅，代码推送才弹横幅，刷新后即消失——只 bump version.json 不改 APP_VERSION 会导致横幅刷新后仍复发）。
- 赛事 / 报名同步：`.github/workflows/update.yml` 自动跑（cron `0 */2 * * *`，UTC 每 2 小时 = 每天 12 次）；本地手动 `python cathy_data/fetch_my_registrations.py`（依赖 `requests`、`beautifulsoup4`、`json5`；失败只打印 WARN、保留旧 `my_registrations.json`，workflow 步骤 `continue-on-error: true`）。
- 视频服务：`python C:\Users\25534\AppData\Local\Temp\deploy_video_worker_named.py cathyvideos`
- 同步服务：`python C:\Users\25534\AppData\Local\Temp\deploy_cathy_worker_content.py`（只换代码、保留 GITHUB_TOKEN 等密钥；旧的 `deploy_cathy_worker.py` 会被拒）
- 部署脚本和 Cloudflare token（`cf_token.txt`）都在 Temp 目录，被清理时需重建；token 不进仓库。
- 测试环境：`deploy_video_worker_named.py cathyvideos-staging` → 自动绑定独立测试桶 `cathy-videos-staging`，测完删除该 Worker。
- 验证：
  - JS 语法：esprima 解析每个 `<script>`（老 esprima 不认 `?.` / `??` / `catch {}` / `\p{}`，先替换再解析；`\p{}` 那条报错是原有写法）。
  - **video_worker.js 改完必须拉线上 `/coach/<token>` 和 `/family` 页面再解析 `<script>`**。
  - 功能：Playwright（手机尺寸）实测；测试时拦截 `save` / `comment_add` / `feed_save` 等写操作，**不要把测试数据写进真实数据**。

## 4. 已知坑（别再踩）

1. 教练页是服务器端模板字符串：内嵌 JS 里写 `\'` 会变成裸 `'` 截断整段脚本；onclick 里别嵌双引号，传参用 `data-*`。
2. 同名全局变量会让整个 `<script>` 块失效（例：`_vBtnStyle` 重复声明曾导致日程页全坏）；新增全局名先 grep。
3. sync 内部写 localStorage 用 `saveUIToLocal`（不触发自动同步），否则无限同步循环。
4. iOS：不能播 `blob:` 视频；`<video preload=metadata>` 不画首帧（加 `#t=0.1`）；同时加载太多 `<video>` 会随机报错；Service Worker 在 iOS 直通不缓存视频；网页切后台 JS 暂停。
5. iOS 相册选视频后要先"导出"才交给网页，这期间切走会被取消，网页无法提前介入。
6. Worker AI 返回的 JSON 有嵌套（日程）时要贪婪匹配 `\{[\s\S]*\}`。
7. 公开仓库：`cathy_data/` 下的邮件摘要、日程等都是公开可读的（见待做「方案 B」）。
8. 家庭钥匙已按用户决定关闭（`video_worker.js` `FAMILY_KEY_REQUIRED = false`，改回 true 即恢复；哈希仍在 R2 `coach/family.json`）。家长端接口因此无鉴权，懂技术的人可调用拿到教练链接。
9. **GITHUB_TOKEN 会过期/被吊销**（2026-10-01 发生过一次：401 → PDF/附件打不开 + 全部同步静默失败）。健康检查：`curl -X POST https://cathysync.frankataix.workers.dev/ -d '{"action":"read","path":"cathy_data/version.json"}' -H 'Content-Type: application/json'`。恢复：本机 `git credential fill`（protocol=https host=github.com）里的有效 token → `PUT /accounts/{acc}/workers/scripts/cathysync/secrets` 更新 `GITHUB_TOKEN`（cf token 在 `Temp/cf_token.txt`）。注意 gho_ 开头的 OAuth token 也可能过期，复发就换长期 PAT。
10. **静态审查查不出线上故障**：审查代码前先 curl 三个活接口（read /file /feed），401/403 一眼可见。
11. **在 Agent 终端里 `git push` 可能挂起**：本机 `GITHUB_TOKEN` 环境变量可能已过期（API 返回 401），`git` 会卡在凭据提示。有效 token 存在 Windows 凭据管理器 `git:https://github.com`（用户 frankataix-gif，`gho_` 开头 OAuth token，会过期）；可用 P/Invoke `CredRead` 读出再 `git push https://frankataix-gif:$token@github.com/frankataix-gif/cathy-fencing.git main`（别把 token 写进 remote URL / 输出）。若该 token 也 401，只能让用户重新授权或提供 PAT。

12. **报名数据合并（import_to_html）必须按最新 fetched_at 选**：同一赛事改名/改 id 会在 `entry_counts.json` 留下新旧两份缓存，`attach_cathy_entries` 用 `pick_freshest_entry`（id 和 URL 各取一条取最新），否则会拿到旧缓存使 JNRWF 等新组别丢失；`merge()` 第二次合并已改为同 URL 一律合并（改名会出现重复卡片）。
13. **四组（Y12 / Y14 / Cadet / Junior）显示逻辑**：`cathy_entries.events`（赛事详情页上捷抵存在的目标组别，0 人也算）➕ `cathy_entries.spots[CODE] = {cap, open}`（Open Spots 剩余名额）。卡片/筛选/日程将用 `CATHY_GROUPS` + `cathyGroupPresent` 判断是否显示该组（count>0 或 events 含该 code），每组标签后用 `spotChipHTML` 显示 `剩 N` / `已满`。`cache_is_current` 要求缓存含 `events` 字段，缺失会自动重抽。

## 5. 待做 / 已商定

- **等用户 iPhone 实测**：App 内播放器录语音（iframe 麦克风）、两台手机红点 / 已读同步、教练页缩略图、返回键。
- 视频交流第二批（已商定顺序）：① 教练新留言邮件提醒（需教练邮箱、发件 Gmail、频率）+ 语音转文字并翻译 + 引用回复 / 修改自己的留言 + 删除权限收紧 + 教练名显示优化；② 画面画线标注 + A-B 段循环；③ 每位教练对话 AI 小结 + 标签统计接入 AI 教练。
- 方案 B：仓库改私有 + 网页搬 Cloudflare Pages（网址会变，主屏幕图标要重加），用户未决定。
- MKV / HEVC 无转码（建议拍 MP4 / H.264 或归档 YouTube）；国内访问 workers.dev 不稳定，需要时绑自定义域名。

---

## UI/UX 通用规范

> 适用于 `fencing_tournament_helper.html` 及所有相关页面。

1. **确认型操作**：删除、编辑、清空等不可撤销操作必须二次确认；删除按钮用 `.danger`（红色）并远离主操作。
2. **输入框**：`box-sizing: border-box`；长文本 `width:100%`，日期 / 短字段 120–170px；小屏全部 100%；字号 16px（防 iOS 缩放）；中文输入法组字时回车不提交。
3. **按钮**：主 `.primary`（`var(--primary)`）、次 `.secondary`（`#e2e8f0`）、危险 `.danger`（`#ef4444`）；触摸目标 ≥ 44px。
4. **模态框**：居中 `min(90%, 420px)`；遮罩 / ESC / 返回手势可关；保留已填内容。
5. **列表与日历**：多日事件用 track 保持同一水平线；排序一致；超长文本省略号。
6. **响应式**：移动端优先，禁止横向滚动；日历格子 `minmax(0, 1fr)`。
7. **反馈**：保存 / 提交时禁用按钮，完成后提示成功或失败；验证失败聚焦第一个错误字段。

## 设计与实现纪律

1. **先复述，再动手**：先简短复述理解，指出方案的优点和潜在问题；不讲技术原理，只讲重点和体验。
2. **尽量一次做到最终版**：减少中间确认；但删除、清空、付费、发送等不可逆操作前仍需确认。
3. **自测 + 自动修 bug**：完成后立即回测（渲染、交互、同步），发现 bug 主动修并告知；不回测不推送。
4. **成熟 App 标准**：复用现有设计系统；列表 / 筛选 / 详情 / 编辑 / 删除 / 空状态 / 加载 / 错误按成熟 App 惯例；同义字段同名。
5. **数据先行**：`cathy_data/*.md` 是单一数据源；没数据时如实说明。

## 璧涗簨鍗＄墖缁熶竴娓叉煋锛?026-12-23锛?- 鎵€鏈夐〉闈㈢殑璧涗簨鍗＄墖缁熶竴鐢?fencing_tournament_helper.html 鐨?buildTournamentCardElement(t, opts) 鐢熸垚锛屾爣绛鹃泦鍚堢敱 tournamentCardTagsHTML(t, effStatus) 鎻愪緵锛堝惈 Region銆佹埅姝㈡棩銆佸悕棰濄€佺骇鍒€佺粍鍒?chip銆佺洿鎾€佽棰戠瓑锛屼笌 USA 棣栭〉瀹屽叏涓€鑷达級銆?- 浣跨敤鏂癸細USA 棣栭〉 renderResults锛堝惈 Region 绛涢€夎鍥撅級銆佹姤鍚嶉〉 renderRegList锛圵aitlist / 宸叉姤鍚嶏級銆乺enderConsiderList銆佹棩鍘嗕簨浠?renderScheduleEventItem锛坕d 浠?t_ 寮€澶寸殑璧涗簨浜嬩欢浼氳嚜鍔ㄩ檮鍔?tournamentCardTagsHTML 鏍囩锛夈€?- 缁勫埆/绛変綅鏍囩缁熶竴甯?.cathy-entries + data-id + data-code锛岀敱 document.body 涓婄殑鍏ㄥ眬 click 浜嬩欢璋冪敤 openEntrantModal(tid, code, label) 寮瑰嚭鍙傝禌鍚嶅崟锛涙柊澧炲睍绀轰綅鏃跺彧瑕佸鐢?tournamentCardTagsHTML 鍗冲彲鑾峰緱鐐瑰嚮寮圭獥鑳藉姏銆備笉瑕佸湪 renderRegList / renderConsiderList 閲屽彟鍐欎竴濂楀崱鐗?HTML銆?


## 赛事退款政策（2026-12-24）
- 数据来源：USA Fencing 详情页内嵌 `var tourneyCart = {...}` JSON 的 `entry_fee_description` / `description` / `registration_welcome_text` 等字段（`cathy_data/fetch_tournament_entries.py` 的 `parse_tourney_json` + `parse_refund_policy`）。
- `entry_counts.json` 每条 cache 保存 `refund: {found, can(yes|partial|no), rate, deadline(YYYY-MM-DD), deadline_text, lines[最多6条英文原文], summary_zh[中文摘要要点], src}`；`summary_zh` 由 `build_refund_summary_zh` 从英文原文提炼（能否退、申请方式、截止/逾期、no-show/时间调整等要点）；`cache_is_current` 要求有 `refund` 字段，旧缓存自动重抓。
- workflow 的 `fetch_tournament_entries.py` 现在也会抓 `not_yet_open` 的未来赛事（为了退款政策）；只跳过已开赛的。
- `cathy_data/import_to_html.py` 的 `attach_refund(merged)` 把 `refund` 写入 TOURNAMENTS（`obj_to_str` 的 extra 字段）。
- 前端 `tournamentCardTagsHTML` 里 `refundTagHTML(t)` 显示「💸 退款：…」标签；`buildTournamentCardElement` 展开详情里 `refundDetailHTML(t)` 显示能否退/退款比率、截止日期、中文摘要要点（`summary_zh`，最多 5 条）；tooltip 用 `refundTagTitle` 显示同样的中文要点。无政策时显示「官网未注明」。`attach_refund` 写进 HTML 前会去掉 `lines`（英文原文只保留在 `entry_counts.json` cache）。
- PWA：`fencing_sw.js` 缓存版本 `cathy-fencing-v50`；HTML 注册 `./fencing_sw.js?version=v35`。
