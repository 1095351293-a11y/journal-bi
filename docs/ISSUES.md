# 问题与解决记录

每次修完一个问题，在这里补一条：**现象 → 原因 → 怎么改的 → 涉及文件 → 对应提交**。
按日期倒序，最新的在最上面。

---

## 2026-12-15

### 47. 跨账户切换、银行对账、制表、打印台账与助手操作衔接

**现象**　切换账页容易丢失工作位置，对账与资金计划依赖手工整理，关闭系统打印框就可能记成已打印。助手难以区分页面选中的流水，手工操作缺少统一变更记录。新增调拨请求还会返回 404。

**原因**　原页面共用一份当前视图状态。打印结束事件不含实际出纸结果。账务入口分散，缺少统一审计与期间保护，调拨处理函数缺少注册路由。制表时逐项换汇后的舍入与汇率调整行精度不同。

**解决**　增加可折叠导航、公司搜索置顶、多标签、日记账列布局、单元格编辑与草稿、批量检查、粘贴和受控撤销。按账户和月份隔离对账，组合与跨日记录保留人工复核，差异可追溯到原流水。新增月末核对、自选期间保护、每日首次访问备份和恢复校验。资金计划复用本机月度模板与规则，支持预算和计划、实际表导出，按逐行分位金额计算汇率调整。恢复调拨创建路由。票据预览与输出分开渲染，增加打印机校准、批量制票、草稿和出纸确认、重打及作废记录。助手增加页面范围、独立窗口、记账偏好、可操作的查询依据及任务进度。未兑现支票沿用原管理流程。

**使用边界**　未自动结账。结账保护适用于通过本应用写入的已入账流水。撤销会检查后续变更和关联记录。自动备份包含账库与凭证附件，票据模板和底图需单独保留。制表需要运行目录上一级已有的 `.workbuddy/skills/monthly-cashflow-plan` 脚本和模板，本月或上月有待分类流水时暂停出表。助手暂停在步骤间生效，刷新后任务需重试。批量打印限同一账户的单页支票，每批最多 30 张。

**验证**　8766 隔离副本与无头 Edge 通过页面、标签、独立窗口、补录、打印和草稿回归。29 个账户、5 个期间核对 580 项金额。补齐副本分类后校验 20 张资金表的 4310 个单元格。另测空表、跨年、多公司、取消勾选、锁账和备份恢复。调拨 21 项、打印 43 项、助手打印 36 项、权限及 `python tools/test_desk.py` 通过。模型流和打印事件使用模拟，未实际出纸。

**涉及文件**　`.gitignore`、`app.py`、`agent_core.py`、`desk.py`、`desk_audit.py`、`desk_bank.py`、`desk_plan.py`、`desk_context.py`、`static/index.html`、`static/app.js`、`static/desk.css`、`static/desk.js`、`static/ledger.js`、`static/reports.js`、`static/assistant.js`、`static/ticket.js`、`static/print/editor.html`、`static/print/jb-bridge.js`、`tools/test_desk.py`。

**提交号**　`b0694c0`

### 46. 票据预览的方向与图像不同步，选 A4 后票面太小

**现象**　点左右箭头时方向文字变了，图片仍按旧方向显示。关闭「打印底图」后预览缺少底图，选择 A4 又会缩小票面。试转后再改纸张，取消也可能留下新方向。

**原因**　预览读取已保存的模板方向，原来的三种方向缺少 180°。预览还直接使用出纸尺寸、偏移和底图开关，改纸张会触发自动保存。附加页的底图选择器没有匹配实际的嵌套结构。

**解决**　放大票面和弧形旋转按钮，每次左转或右转 90°。按当前页的票面尺寸合绘底图和字段，纸型和偏移只用于输出。点「继续打印」应用弹窗设置，取消时丢弃。模板、旧版入口、各页打印和 PDF 均支持 180°，实际底图输出仍由「打印底图」控制。

**验证**　8766 隔离实例使用数据库与 6 套模板副本。无头 Edge 逐项核对四向旋转、回转、取消、保存回读、A4 和双页底图开关，验证 PDF 页数与尺寸。打印接口自测 43 项通过，未实际出纸。

**保存回归**　仓库旧版桥接脚本直接从命令结果外层取模板，保存草稿后再读仍是旧方向。同步运行目录已修正的脚本，从 `.result` 取模板并更新缓存版本。

**涉及文件**　`static/print/editor.html`、`static/print/jb-bridge.js`、`static/app.js`、`static/index.html`、`print_tpl.py`、`agent_print.py`。

**提交号**　`046361a`

## 2026-12-14

### 45. 抓一次共享中心单据，让人登录了 4 次

**现象**：用户问「为什么刚刚登陆了这么多次」。为给 4 笔待付款单据登账，一轮里起了 4 次浏览器（列待办 → 探菜单 → 点已审任务 → 抓详情），每次都停在登录页，用户手工登录 4 遍。

**原因**：
- FSC 的登录凭证 `ZTESSCAUTH` 是 `is_persistent=0 / has_expires=0` 的**会话 cookie**（读 profile 的 `Default/Network/Cookies` 确认，只有 `user_language` 是持久 cookie），浏览器进程一关就销毁，profile 目录带不走；
- 而 `run_fsc.py` 原先每次 `launch_persistent_context` 都是全新进程，脚本跑完 `ctx.close()`，所以「一次任务拆成多个进程」等于「每一步都重新登录」；
- 技能文档里「同一 work-dir 下次通常免登录」这句是错的，误导了拆分执行。

**解决**：
- 新增 `scripts/fsc_session.py`：`launch()` 启动后把 `_auth_cookies.json` 里的 cookie `add_cookies` 注回去（session cookie 保持 `expires=-1`）；`ensure_login()` 只有真的落在登录页才等人，登录成功自动 `save_cookies()` 刷新存档；`check_login.py` 用来几秒钟确认存档是否还有效。
- `run_fsc.py` 改用 `fsc_session.launch/ensure_login`，并加 `--auth-file`；单进程内完成「登录 → 抓取 → 解析」。
- 文档改口径：会话 cookie 是硬限制，但**能靠存档复用**；明确写「别把一个任务拆成多次启动浏览器」。

**验证**：首次跑 `check_login.py` 弹登录，用户登完存下 2 条 cookie（`ZTESSCAUTH`/`user_language`）；再跑一次 9 秒直接进系统，`ROWS: 4`，无登录。存档在 `data/fsc_profile/_auth_cookies.json`（`data/` 已 gitignore，不入库）。

**涉及文件**：`skills/fsc-boe-extract/scripts/fsc_session.py`（新增）、`check_login.py`（新增）、`run_fsc.py`、`skills/fsc-boe-extract/SKILL.md`

**提交**：本次

---

## 2026-12-10

### 44. 票面上传的日期不是票面日期；上传页改成「一个按钮 + 匹配弹窗」

**现象**：票据打印 → 上传流水，票面写 `2026/10/9`，上传后流水日期却是今天（用户问「为什么不是按照规定好的日期上传」）；上传页堆着草稿表单、AI 判断、重置一堆东西；传错的流水看不到、改不了。
**原因**：① 前端 `jbpDate` / 后端 `print_ai._day` 都只按「去掉非数字后 8 位」判断，个位数月/日（`2026/10/9` 只有 7 位）解析失败 → 草稿默默退回今天；② 草稿里勾了「未兑现」时日期输入框仍可编辑，但服务端 `pend_date` 会强制写成今天，界面和入库不一致；③ 上传没有留痕，撤回只能去日记账里手动删。
**解决**：
- 日期解析先按 `/ - . 年 月` 切年月日，再退回纯数字兜底；解析不出时在过程记录里明确提示，不再默默换成今天。
- 上传页只留一个「📥 上传流水」按钮；点开是与日记账编辑流水同风格的表单弹窗，先显示系统匹配结果（状态条按「读票面 → 查历史 → 归堆」逐步显示），可逐项手改，也可点「AI 重新匹配」。
- 新增 `POST /api/print/link/match`：按历史相似流水（对方/摘要相似度 + 金额/币种）给出账户、收支、支付方式、摘要，并附前 3 条依据；找不到历史才退回按币种规则。
- 新增 `print_uploads` 表与列表/撤回/清除接口：`from_print=1` 的写入自动留痕；新增的撤回即删除该笔，覆盖的撤回还原上传前快照；「清除」只从列表移除，不动流水。
- 弹窗里勾「未兑现」时日期锁今天（与服务端口径一致）。
**涉及文件**：`app.py`（`print_uploads` 建表、`_entry_snap`/`_log_print_upload`、`/api/print/link/match`、`/api/print/link/uploads*`、`_delete_entry_full` 抽出）、`print_ai.py`（`_day`）、`static/app.js`（`jbpDate`、`jbpUpOpen/Match/Submit`、上传记录列表、`closeModal` 解绑钩子）、`static/style.css`（`.jbp-up*`、`.upm-*`）、`static/index.html`（`app.js?v=2.28.0`、`style.css?v=2.27.0`）
**验证**：8766 副本（真实数据拷贝）——`/api/print/link/match` 用「2026/10/9 + 潘思贤 + MOP5,648 + 水网费」返回 `2026-10-09`、澳门华人银行葡币支票户、支出，附 6 条历史依据；新增→撤回后该笔 404；覆盖→撤回后日期/金额/摘要逐项还原；清除单条/全部后列表归零。无头 Edge 真渲染：上传页无草稿表单、按钮打开弹窗、匹配状态与字段正确（日期 2026-10-09）、提交后弹窗关闭并出现在上传记录里，页面无 JS 报错。
**提交**：2be9311

### 45. 澳门支票匹配到库存现金；上传弹窗没标签；没选流水时票面带默认内容

**现象**：① 澳门支票、金额只写「476」，匹配结果落到「库存现金（澳门币）」，把握 15%；② 上传弹窗没有标签可选；③ 刚进票据打印、还没选流水时，右边票面显示上一张记录的内容。
**原因**：① 票面金额没写币种前缀时 `ccy` 为空，`rule_book` 退回 `accounts[0]`，而账户查询是 `kind DESC`（cash 排在 bank 前）→ 正好选中库存现金；模板名（澳门支票/香港支票…）这个最可靠的币种线索没用上；② 弹窗没做标签控件；③ 编辑器默认激活的是模板里最后一张记录，没有被清空。
**解决**：
- 增加模板名 → 币种（`_tpl_ccy`，与前端 `jbpTplCcy` 同词表）；币种确定后在同币种里取**最近最常用的银行账户**，现金只在最后兜底；账户查询改为 `CASE WHEN kind='cash' THEN 1 ELSE 0 END`（银行在前）。
- 上传弹窗加「标签（可多选）」一排 chip，提交带 `tag_ids`。
- 进入打印视图且没选流水时，自动开一张全部字段为空的「空白票据」草稿：不推服务端（实测 sync=0），选流水时静默替换，丢弃不写红字；`blanking` 标记让自动填空的回执不进过程记录。
- 匹配把握 < 50% 时状态条改用黄色提醒，不再一律绿色「✓」。
**涉及文件**：`app.py`（`_tpl_ccy`、`/api/print/link/match` 账户选择）、`static/app.js`（`jbpBlankTicket`/`jbpMaybeBlank`、标签 chips、`tag_ids` 提交）、`static/style.css`（`.upm-match.warn`、`.upm-tags`）、`static/index.html`（`app.js?v=2.28.1`、`style.css?v=2.27.1`）
**验证**：线上 8765 只读调用匹配接口——「澳门支票 + 富华酒店有限公司 + MOP476 + 富华酒店蛋卷款」返回「澳门华人银行葡币支票户 / 支出」，依据 5 笔历史相似流水；无头 Edge 实测进入打印视图票面 0 个非空字段、0 次 sync，弹窗 4 个标签 chip 可勾选，页面无 JS 报错。
**提交**：本次

---

## 2026-12-08

### 43. 「集团下拨」勾选改口径：支出照常记，另补一笔等额收入

**现象**：上一版勾上后把支出栏禁用了、还自动改摘要，方向反了——用户要的是「支出照自己写的摘要正常记，系统额外补一笔收入『收集团资金下拨』」。
**原因**：`group_in` 上一版被当成「这笔是收入」的标记，前端勾选时直接禁支出、填摘要。
**解决**：`group_in` 改为「这笔支出是集团拨款付的」——支出原样入库（不带标记），后端 `_sync_group_income()` 在同一账户、同日期补一笔等额收入，摘要「收集团资金下拨」、`group_in=1`，两行 `group_link` 互指。改金额时收入跟着改；取消勾选删收入；删任一条时另一条一并处理。新增 `entries.group_link` 列。前端只留勾选框和一句说明，不再动任何字段。
**涉及文件**：`app.py`（`group_link` 迁移、`_sync_group_income`、`add_entry`/`upd_entry`/`del_entry`）、`static/app.js`（勾选框态 `e.group_in||e.group_link`、`groupIn()` 简化）、`static/index.html`（`app.js?v=2.27.1`）
**验证**：8766 副本——API 20 项全过：支出 1200 照记、自动收入 1200/同账户/同日期/摘要正确/互指；改 1500 收入跟着变且只有一条；取消勾选删收入；重新勾选再生成；删支出连带删收入；不勾选不生成；收入类勾选不重复生成。UI（CDP + 无头 Edge）：勾选后收支两栏都可编辑、摘要不被改写、提示正确；填「付11月办公室租金」1200 保存后库里 2964 支出 1200 + 2965 收入 1200（`group_in=1`）。
**提交**：本次

### 42. 调拨不能换卖出账户、不能填小明细；「集团给」位置不对，改到普通流水做勾选

**现象**：调拨弹窗里卖出账户是死文本（只能改买入），也没有「多笔合记 / 小明细」；上一版把「集团给」做成调拨的方向，用户觉得走错地方——集团拨款本质就是一笔收入，应该在普通流水里勾一下。
**原因**：调拨表单沿用早期结构（卖出固定为当前账户）；明细编辑器只挂在 `#nfGroup`（普通流水）；集团给上一版是用 `from_account_id=0` 的单腿调拨实现的，绑在调拨里。
**解决**：① 卖出账户改成下拉（全部账户，按公司分组、组内银行优先带 🏦/💵），换户时重建买入选项并联动币种；② 调拨加独立的小明细编辑器（`trItems` / `#trItemEditor`），保存时 `items` 挂在调出腿，编辑时从 `out.items` 回填；③ 撤掉调拨里的方向切换，普通流水加「⬇️ 集团下拨」勾选：勾上后支出栏禁用、摘要自动填「收集团资金下拨」、入库写 `entries.group_in=1`，列表 `badge()` 显示「集团下拨」标记。后端保留 `from_account_id=0` 的单腿能力（接口层仍可用），但 UI 不再提供。
**涉及文件**：`app.py`（`group_in` 迁移与校验、`add_entry`/`upd_entry` 落库、`add_transfer`/`upd_transfer` 接收 `items`）、`static/app.js`（`trFromOpts`、`trFromSel` 联动、`trItems` 编辑器、`groupIn()` 勾选逻辑、`badge()` 加标记）、`static/style.css`（`.badge.grp`、去掉 `.tr-dir`）、`static/index.html`（`app.js?v=2.27.0`、`style.css?v=2.26.6`）
**验证**：8766 副本——API 11 项全过（group_in 增改查、默认 0、调拨带明细挂调出腿、换卖出账户、明细替换、转出集团外部仍单腿、不带 items 时明细不丢）。UI 用 CDP 驱动无头 Edge：勾「集团下拨」后支出栏禁用、摘要自动填、777 入库 `group_in=1`；调拨里卖出下拉 29 个选项、切换后币种变 HKD、两条明细合计 300、保存后库里 2972 腿挂 2 条明细（100+200）、编辑回填 2 行且合计 300。
**提交**：本次

### 41. 资金调拨只有「转出去」，没有「集团给」

**现象**：调拨弹窗的卖出账户固定是本账户，买入账户可以选「集团（外部）」，也就是只能记「本账户 → 集团外部」的支出；反过来「集团把钱拨进来」没有入口，只能退回普通流水手记一笔收入（用户截图里的「收集团资金下拨」就是这么来的）。
**原因**：调拨的前后端都把 `from_account_id` 当成必填（`add_transfer` 里 `if not faid: 请选择调出账户`），一条调拨永远有一条调出腿；UI 也没有方向概念。
**解决**：调拨加方向——`⬆️ 本账户 → 其他账户`（原逻辑）与 `⬇️ 集团（外部）→ 本账户（集团给）`。集团给时 `from_account_id=0`、`to_account_id=本账户`，只生成一条收入腿（`transfer_id` 有值、`transfer_peer=0`）。后端 `add_transfer` / `_transfer_fields` / `upd_transfer` / `get_transfer` 全部改成「至少一侧有账户」，`upd_transfer` 重写为对称处理：换方向时该补的腿补上、该删的腿删掉、peer 重新互指。前端 `setTrDir()` 负责切换显示（卖出账户显示「集团（外部）」、买入下拉换成固定账户、只留「收到金额」一个输入框），编辑已有集团给流水时自动开在该方向并回填金额。
**涉及文件**：`app.py`（`add_transfer` / `_transfer_fields` / `get_transfer` / `upd_transfer`）、`static/app.js`（`trDir` / `setTrDir` / 提交分支 / 编辑回填）、`static/style.css`（`.tr-dir` 按钮）、`static/index.html`（`app.js?v=2.26.9`、`style.css?v=2.26.5`）
**验证**：8766 副本——API 17 项全过：新增集团给只出收入腿、余额 +500、GET 回读 out=None、改账户改金额、补出调出腿、再切回集团给时调出腿被删、转出到集团外部仍单腿、两边都空与同账户均 400。UI 用 CDP 驱动无头 Edge 实测：切「集团给」后卖出账户显示「集团（外部）」、买入下拉消失、只剩「收到金额 *」、提示正确；填 321 保存后库里有 `account 4 / debit 321 / transfer_id / peer 0`；点该笔编辑自动停在集团给方向、金额回填 321。
**提交**：本次

### 40. 编辑流水换不了账户；弹窗打开时左上角还露着账户选择器

**现象**：编辑流水时账户是写死的（`account_id` 直接取原值），记错账户只能删掉重录；另外弹窗打开后，屏幕左上角那个「🏦 公司 · 账户 ▾」按钮被遮罩压着还露在标题左边，看着像弹窗的一部分。
**原因**：① 弹窗只有 `descr/金额/标签` 这些字段，`PUT /api/entries/<id>` 的 UPDATE 语句里也没有 `account_id`；② `#jrAccPick` 是普通页面元素，遮罩只管压暗不隐藏，宽弹窗一开它就贴在标题左侧。
**解决**：① 编辑弹窗（仅普通流水）新增「账户」下拉，按公司分组、组内银行优先并带 🏦/💵，支持跨公司；换账户时「收入/支出」后面的币种跟着变，币种不同给红色提示（金额不自动折算）。后端 `upd_entry` 允许改 `account_id`，校验账户存在；调拨流水直接拒绝（账户要走「资金调拨」的卖出/买入）。② `openModal/closeModal` 给 `body` 挂 `modal-open`，CSS `body.modal-open #jrAccPick{visibility:hidden}`。
**涉及文件**：`app.py`（`upd_entry`）、`static/app.js`（`accPickHTML`、`accSwitch` 提示、提交带 `account_id`、`modal-open` 类）、`static/style.css`（隐藏规则）、`static/index.html`（`app.js?v=2.26.8`、`style.css?v=2.26.4`）
**验证**：8766 副本——API：账户 4→5 同公司换户 200、跨公司 200、金额未动、旧户查不到、新户能查到；余额 4 号 −212.19、5 号 +212.19，两户合计不变，复原后回到原值；调拨流水换账户 400、账户不存在 404。UI：普通流水模式出现「账户」下拉（当前账户选中、币种随切换变、跨币种红字提示），切「🔄 资金调拨」后该下拉与提示一并消失、切回恢复；弹窗打开时左上角账户选择器不再出现，关闭后恢复。
**提交**：本次

### 39. 「银行 / 现金」分段只能看不能收，账户多了还是要滚

**现象**：看板和账户下拉里新加的「🏦 银行账户 / 💵 库存现金」小标题是死文本，账户一多（单公司 7 个、全部公司 30 多个）还是得整列滚。
**原因**：第 37、38 条只做了分组渲染，`jrCollapsedCo`（按公司收起）没往下延伸到 kind 层级，看板更是完全没有收起状态。
**解决**：小标题改成 `<button data-action>`，加两套独立状态 `jrCollapsedKind` / `dashCollapsedKind`（key 统一为 `co:<公司id>:bank|cash`），点一下隐藏该段条目、箭头 ▾→▸，再点恢复；空组仍不渲染，收起状态只存在内存里（与 `jrCollapsedCo`、`cashFoldCo` 同口径，刷新归位）。
**涉及文件**：`static/app.js`（`jrCollapsedKind`/`dashCollapsedKind`、`apickGroups(list,key)`、看板 `kindBlock(list,coId)`、`apick-kind`/`dash-kind` 两个 case）、`static/style.css`（`.apick-sg-h`、`.acc-kind-head` 按钮化 + hover）、`static/index.html`（`app.js?v=2.26.6`、`style.css?v=2.26.3`）
**验证**：8766 副本 + 无头浏览器——看板点「🏦 银行账户 4 个」四张卡片收起、箭头转 ▸，再点复原；下拉里点银行段只收银行、现金段照常显示，再点恢复；两次抓控制台均为空，无 JS 报错。
**提交**：本次

### 38. 看板账户卡片与调拨的买入账户下拉，还是银行现金混排

**现象**：账户选择器分好银行/现金后，看板（总览）的账户余额卡片、以及新增流水切「资金调拨」后的「买入账户」下拉仍是平铺，银行户和库存现金交错。
**原因**：`renderDashboard()` 的 `cardsHTML` 只按公司分组（`co-group-head` + 一个 `grid-cards`）；`trOptsHTML()` 只按公司出 `<optgroup>`，组内顺序随 `S.accounts` 原样；打印记账确认层的账户下拉（`jbpBook` 的 `data-jbf="account_id"`）也是平铺 `<option>`。
**解决**：抽出 `kindGroups(list)`（银行在前、现金在后，空组自动丢掉）作为唯一口径，`apickGroups` 改为复用它；看板每组内插 `.acc-kind-head` 小标题再铺卡片；调拨下拉用 `kindGroups().flatMap()` 排序并在选项文字前加 🏦/💵；打印记账下拉改成两个 `<optgroup>`（银行账户 / 库存现金）。
**涉及文件**：`static/app.js`（`kindGroups` / `apickGroups` / `renderDashboard` / `trOptsHTML` / `jbpBook`）、`static/style.css`（`.acc-kind-head`）、`static/index.html`（`app.js?v=2.26.5`、`style.css?v=2.26.2`）
**验证**：8766 副本 + 无头浏览器——看板 6 家公司每组先「🏦 银行账户 N 个」后「💵 库存现金 N 个」，卡片各归各位；新增流水→资金调拨→买入账户下拉首项「🏦 集团（外部）」，其后每组银行项都在现金项之前且带图标。
**提交**：本次

### 37. 账户下拉里银行和现金混在一起，找账户要靠扫

**现象**：日记账顶部账户选择器（`#jrAccPick`）一家公司下面银行户和库存现金混排，同一币种的三四个「库存现金（…）」夹在银行户中间，越长越难扫。
**原因**：`jrPickHTML()` 里单公司模式直接 `accs.map(apickItem)` 平铺；全部公司模式也只按公司分组，公司内部仍是平铺，没有用上 `accounts.kind`（bank / cash）。
**解决**：新增 `apickGroups(list)`，公司内部再分两段——`🏦 银行账户` 在上、`💵 库存现金` 在下，各带数量角标；单公司模式与「全部公司」的每组都走它（没有该类型账户的分段不渲染）。样式加 `.apick-sg / .apick-sg-h`，段间虚线分隔，条目左缩进对齐。
**涉及文件**：`static/app.js`（`apickGroups` / `jrPickHTML`）、`static/style.css`（`.apick-sg` 系列）、`static/index.html`（`app.js?v=2.26.4`、`style.css?v=2.26.1`）
**验证**：隔离实例（`journal.db` 副本，8766）无头浏览器实测——单公司模式展开为「🏦 银行账户 4 / 💵 库存现金 3」，银行在前；切「全部公司」后 6 家公司每组内部都分两段，无账户错位（南方建筑置业无现金户，只显示银行段）。
**提交**：本次

### 36. 编辑流水里没有资金调拨：普通流水转不了调拨，调拨也改不了调入账户

**现象**：新增流水有「📝 普通流水 / 🔄 资金调拨」切换，编辑流水却没有；点开一条已有的调拨流水只显示一个灰徽章，想换调入账户或改两边金额无从下手，只能删了重记。
**原因**：调拨在库里不是「一笔流水的字段」，而是**两条成对流水**（`transfer_id` 相同、`transfer_peer` 互指），创建只走 `POST /api/transfers` 一个事务插两条；编辑走的是单条 `PUT /api/entries/<id>`，只能同步日期、同额时镜像金额，**没有「新建/搬走/删除对方腿」的语义**，所以前端故意不给入口——给了就会写出只有一半的调拨。
**解决**：
- 后端新增三件套：`GET /api/transfers/<tid>`（取整组原值）、`PUT /api/transfers/<tid>`（整组改：换调出/调入账户、两边金额、日期摘要备注；调入账户改成集团外部时删掉对方腿，从外部改回账户时补建对方腿）、`POST /api/transfers/convert/<eid>`（普通流水转调拨：本笔记为调出支出，另建对方收入并配对，带多笔明细的拒绝转换）；
- 校验口径抽成 `_transfer_fields()`，与新增调拨共用；`_transfer_legs()` 按 `credit>0` / `debit>0` 认调出/调入腿；
- 前端：编辑普通流水也显示模式切换（提示「本笔原为收入会改成调出」），编辑已有调拨则直接开在调拨模式并异步回填卖出账户/买入账户/两边金额（`trOptsHTML()` 支持按任意调出账户重建下拉）；
- 提交分支：已有调拨 → `PUT /api/transfers/<tid>`，普通流水 → `POST /api/transfers/convert/<eid>`，新增仍走 `POST /api/transfers`。
**涉及文件**：`app.py`（`_transfer_legs` / `_transfer_fields` / `get_transfer` / `upd_transfer` / `entry_to_transfer`）、`static/app.js`（`openEntryModal` 的 `modeSeg`、`trOptsHTML`、调拨回填、submit 分支）、`static/index.html`（`app.js?v=2.26.3`）
**验证**：
- 后端 25 项断言全过（隔离实例 + `journal.db` 副本）：普通→调拨跨币种（1000 MOP → 1080 HKD）配对正确；换调入账户、换调出账户、改两边金额后 `GET` 逐项对齐；改成集团外部后对方那条 404 消失、`transfer_peer=0`；再改回公司账户会补建对方腿并重新互指；调出=调入 400、带明细转换 400、已是调拨再转换 409；老 `PUT /api/entries` 改日期仍同步对方；
- 无头浏览器真渲染（8766 副本）：点开调拨流水，弹窗直接是调拨表单，卖出账户/买入账户/300·300 全部回填；普通流水 88 点「🔄 资金调拨」选库存现金保存后，出现配对两笔（4 号账户支出 88、11 号账户收入 88）；改卖出金额 90 保存后两条腿同时变 90。
**提交**：本次

### 35. 网银导出的「Excel」一导入就报 Unsupported format，助手只能让人另存为 xlsx

**现象**：上传「澳门南方工商.xls」让 AI 导入，工具直接报 `读文件失败：Unsupported format, or corrupt file: Expected BOF record; found b'<?xml ve'`，回复变成「请在 Excel 里另存为 xlsx 再传」——用户问「为什么不能像正常 agent 一样」。
**原因**：网银「导出 Excel」多半是 Excel 2003 XML（SpreadsheetML）或 HTML 表格，只是扩展名写成 `.xls`；`agent_files._xls_preview` 与 `agent_write._read_table` 都只按扩展名调 xlrd/openpyxl，完全不看内容。另外这类电子回单没有收付标志列、只有付方/收方账号，单列金额在无标志时默认按收入处理，133,402 的转账会被记反方向。
**解决**：
- `agent_files` 新增 `sniff_table` / `read_spreadsheetml` / `read_html_table` / `table_preview`，按文件头（`office:spreadsheet`、`<html`、`<table`）认真正的格式；`_xls_preview` 与 `parse_file`（xml/html）改走这套，上传时不再存「解析失败」；
- `agent_write._read_table` 复用 `agent_files` 的同一套实现（不再各写一份，避免只改一半），`w_import_file` 允许 `.xml/.html/.htm`；
- 导入时若没有收付标志列，用付方/收方账号与本账户 `account_no` 比对定方向（支持 `3602001011*****` 这类掩码，比前 8 位），判不出才回退「先按收入处理」。
**涉及文件**：`agent_files.py`（`sniff_table` / `read_spreadsheetml` / `read_html_table` / `table_preview` / `_xls_preview` / `parse_file`）、`agent_write.py`（`_read_table`、`w_import_file`）
**验证**：用 `data/journal.db` 副本起隔离实例（`JOURNAL_DATA_DIR` 临时目录），真实文件跑通——预览出 3 行 20 列表格；导入 2 笔、**均为支出**、合计 133,406.50（4.50 跨行手续费 + 133,402.00 转账），与回单「付方账号=本账户」一致；xlsx（17 行）与 csv（8 行）读取回归正常。
**提交**：本次

### 34. 已经切到「完全访问」、账也确实改了，助手还追一句「这次没有真的生成草稿」

**现象**：权限设成「完全访问」后改流水，工具记录里明明跑完了 `批量修改流水`（7 笔已是目标值，返回 `no_change`），助手正文也说「确实已经改好了」，末尾却被追加一句「⚠️ 这次没有真的生成草稿（我只回了话，没调工具）」。下一轮模型读到这句，又当成自己说过的话，回「我上一轮说没生成草稿是我记错了」，来回打转。

**原因**：`run_agent_stream` 末尾的兜底只判 `emitted_proposal`（这一轮有没有推草稿卡），没判「有没有成功跑过写工具」。完全访问／自动写入模式是**直写落库**（返回 `auto: true` + `wid`），不产生草稿卡；`propose_update_entries` 遇到「本来就是这样」返回 `no_change` 也不出卡。这两种情况都被误判成「只回了话没调工具」。

**解决**：加 `write_ok` 标记，本轮任何写工具成功（含直写、含 `no_change`）即为真；兜底条件改成 `not emitted_proposal and not write_ok and route.get('write') and claims and not asking`。

**涉及文件**：`agent_core.py`（`run_agent_stream`）

**验证**：`py_compile` 通过并重启 8765；判定条件已覆盖「直写无草稿卡」「no_change 无草稿卡」两种情形。

**提交**：本次

---

## 2026-12-03

### 33. 新增流水想把单据丢给 AI，让它读出来直接填好

**现象**：拿到发票/收据/回单，还得自己看日期、对方单位、金额，一个个敲进新增流水弹窗；摘要和收/支方向也常判断错。

**原因**：新增流水只有手填一条路，附件区是「凭证存档」，保存后才有意义，不参与录入。

**解决**：
- 新增流水弹窗顶部加「🤖 上传单据，AI 帮你填」：点击或拖入图片 / PDF；
- 后端新接口 `POST /api/agent/parse-entry`：复用 `agent_files.save_upload()` 存文件 + `agent_core.build_user_content()` 拼多模态消息（图片走 vision、PDF/DOCX 走文本提取），再用 `llm_chat()` 让模型只回一个 JSON；
- 提示词里带上当前账户（公司·账户·币种）和今天日期，并写明方向判定：钱从本账户出去 → `credit`，进来 → `debit`，两者只能一个大于 0；
- 前端拿到字段后逐个填进表单（日期 / 摘要 / 对方 / 单据号 / 收或支 / 备注），同一张单据同时 push 进 `stagedFiles`，保存流水时顺带当凭证附件上传；
- 识别结果用内联提示条显示「已识别：摘要 · 收入 18,500.00 · 对方单位，核对后点保存」，失败也只在原处提示，不弹窗打断；
- **只填表不写库**：金额要不要改、记不记账，仍然由人点保存决定；
- 编辑已有流水时不显示这个区块（凭证早已挂好，没必要再识别）。

**顺带修的**：表单变长后「保存」按钮沉到滚动区底部，给 `#modalBox .modal-actions` 加 `position:sticky;bottom:0`，长表单里按钮常驻可见。

**涉及文件**：`agent.py`（`parse_entry` / `ENTRY_PARSE_PROMPT` / `_json_of`）、`static/app.js`（`aiBlock` 与 `aiParseEntry`）、`static/style.css`、`static/index.html`（版本 2.16.2）

**验证**：造了一张 MOP 18,500 的保安服务费收据图片，模型 4 秒返回
`{date:2026-12-01, description:收保安服务费, party:广东昆仑保安服务有限公司, check_no:R-20261201-08, debit:18500}`，
浏览器端上传→自动填表→保存全流程通过，落库后该笔为收入 18,500、带 receipt.png 附件；编辑态确认不出现 AI 区块，保存按钮在视口内。

**提交**：本次

---

### 32. 跨币种调拨要能分别填卖出/买入金额（港币户换人民币户）

**现象**：粤澳新资源经常「付葡币换港币 / 收葡币兑换港币」，同一个币种换另一个币种，两边金额不相同。若只按一个金额复制到对方账户，人民币户的进账和港币户的出账就对不上。

**原因**：最初的调拨只按「同一笔金额搬来搬去」设计，没有考虑汇率导致的差额。

**解决**：
- 调拨表单改成「卖出账户 → 买入账户」两栏：卖出金额（调出账户币种）、买入金额（调入账户币种）；
- 调入账户币种与调出相同时，买入金额自动跟着卖出金额走（仍可手改）；
- 币种不同时右边金额独立填写，提示「跨币种（HKD → CNY）：先填卖出金额，再填买入金额，两边按各自币种同时入账」；
- 后端 `POST /api/transfers` 收 `amount` + `to_amount`，两条流水各自按本账户币种落账。

**涉及文件**：`app.py`（`add_transfer`）、`static/app.js`（`openEntryModal` 的调拨表单、`syncTrTo`）、`static/style.css`

**验证**：港币支票户卖 10,000 HKD → 人民币存折户买 9,120 CNY，港币户余额 -36,315.30 → -46,315.30（支出 10,000），人民币户 84.14 → 9,204.14（收入 9,120），两笔都带 🔄 调拨标记。

**提交**：本次

---

### 31. 新增流水里没有资金调拨：同一公司账户之间搬钱要手记两条

**现象**：银行取现进库存现金、上缴集团资金池、港币换人民币，每笔都要在调出账户记一笔支出、再切到另一个账户记一笔收入，摘要还得自己对齐，漏记一边账就差了。

**原因**：原来只有「普通流水」一种录入模式，一笔流水只落在一个账户上，没有成对记账的概念。

**解决**：
- 新增流水弹窗顶部加模式切换：`📝 普通流水` / `🔄 资金调拨`（编辑已有流水时不显示切换）；
- 调拨模式只需选「调入账户」+ 填金额，调出账户就是当前账户；下拉按「本公司其他账户 / 各公司账户」分组，另有「🏦 集团（外部）」选项——选它只记调出方一笔支出，不生成对方流水；
- 保存调 `POST /api/transfers`，事务内同时插两条流水：调出方记支出、调入方记收入，共用 `transfer_id`，`transfer_peer` 互指对方 id；
- 日记账列表在摘要后显示 🔄 调拨徽标，hover 能看到「与流水 #N 成对记账」；
- 改金额/日期时后端同步对方（两边原本同额才同步金额，跨币种只同步日期）；删除任一边，另一边跟着删，前端 confirm 文案会提示。

**涉及文件**：`app.py`（SCHEMA / `_migrate` / `add_transfer` / `del_entry` / `upd_entry`）、`static/app.js`、`static/style.css`、`static/index.html`（版本 2.16.1）

**验证**：`_transfer_selftest.py` 用副本库跑 21 项断言全通过（同币种、跨币种、集团外部、改金额同步、删除联动、参数校验）；浏览器实测粤澳新资源港币支票户 → 人民币存折户，两账户余额各按各的币种变动正确。

**提交**：本次

---

## 2026-12-02

### 30. Agent 面板不能遮住左侧页面，左侧要实时适应变窄

**现象**：上一版把 <1500px 改成浮层，左侧排版不动但被面板盖住（日记账「实际余额」列、行内按钮看不见），用户要的是「不遮挡 + 左侧实时让位重排」。

**原因**：布局策略选错方向——浮层覆盖与并排让位被当成二选一，实际要的是始终并排、且让位后内容能优雅降级。

**解决**：
- `body.agent-open #main` 恢复始终 `margin-right:calc(var(--agent-w) + 20px)`，去掉 1500px 媒体查询条件；主区与面板之间永远留 10px 间隙，`overlap` 恒为 false
- 内容侧适应规则：卡片栅格 `minmax(240px,1fr)` 自动降列；`.tbl{min-width:640px}` + `.tbl-wrap{overflow:auto}` 改为横向滚动而不是压列；顶栏搜索框 `clamp(140px,20vw,340px)`；`#content`/`#topbar` 内边距收窄
- 面板宽度自适应：`agentWidth()` 按窗口给默认值（≥1440 用 400、≤1440 用 360、≤1180 用 320），并限制 `vw-420` 上限，保证左侧至少 420px；拖动保存值仍优先
- 拖动面板左边缘时 `body.agent-resizing` 关掉过渡，左侧宽度跟手实时变化

**涉及文件**：`static/style.css`、`static/app.js`、`static/index.html`（版本 2.15.9）

**验证**：1920 / 1440 / 1280 三档实测 `#main.right < #agentDock.left`，无重叠；日记账表格 1280 下容器 650px、内容 1033px，走横向滚动；控制台零报错。

---

### 29. 打开 Agent 面板会把左侧内容压扁（后被 #30 推翻：改为始终并排让位）

- **现象**：点开右侧 AI 面板后，主区域被 `margin-right:400px` 挤掉，账户卡片从 4 列变 2~3 列、每张只剩 270px 宽，数字和「未兑现支票」挤成两三行，看板像是被压坏了。
- **原因**：面板当初按「并排让位」设计（`body.agent-open #main{margin-right:var(--agent-w)}`），窗口不够宽时让位出来的空间只剩四五百像素，卡片栅格（minmax(270px,1fr)）被迫降列。
- **解决**：改成**按窗口宽度自动切两种姿态**，并顺手把面板做成浮窗（四边留 10px、圆角、大阴影），让它看起来就是浮在页面之上：
  - `≥1500px`：仍并排——`#main` 让出 `面板 + 20px`，表格右侧列（状态/删除）完整可见；
  - `<1500px`：浮层——`#main` 的 margin 归零，**左侧排版一动不动**，面板盖在右侧；要看被挡的部分把左边缘往左拖窄，或按 ✕ / Esc 收起。
  - 窄屏（≤900px）保持原来的抽屉 + 遮罩。
- **涉及**：`static/style.css`（`.agent-dock` 改浮窗几何、新增 1500px 断点，删除全局 margin-right）、`static/index.html`（2.15.8）
- **验证**：无头 Edge 1600px：`#main` 1384 → 964，表格「状态」列可见；1200px：`#main` 984 → 984 完全不变，卡片列宽与未开面板时一致；两档宽度下五个视图巡检控制台零报错。

### 28. 总览看板只留账户余额：KPI 概览行、提醒条、收支柱状图全部撤掉

- **现象**：看板顶部挤了 5 个 KPI 卡（总资产 / 银行余额 / 库存现金 / 未兑现支票 / 定期存款），下面又跟「近 6 个月收支」柱状图，真正天天看的「账户余额」被压到屏幕中间；KPI 的数字和卡片区其实重复（卡片已经逐户列出余额）。
- **解决**：`renderDashboard` 精简成两段——**账户余额卡片**（全部公司时仍按公司分组）+ **定期存款概览表**；删掉 KPI 行、标签/定期到期提醒条、柱状图与 `barChart()` 函数，连带清掉只为它们计算的 `assetBook / totalBank / cashMop / pendOut / pendIn / depTotal / depAccs / mrows / alertTags / depAlerts / nextDue`、`days` 等变量。
- **注意**：定期到期提醒在看板不再出现，改由「定期存款」页的状态列（7 天后到期 / 已到期高亮）与左侧「待办提醒」徽标承担。
- **涉及**：`static/app.js`（`renderDashboard`，删除 `barChart`）、`static/index.html`（2.15.6）
- **验证**：无头 Edge 打开看板：`.kpis` 不存在、页面内无 `svg`，首屏第一行即「🏦 南粤科技有限公司 · 账户余额」；切「全部公司」正常分组；七个视图巡检控制台零报错。

### 27. 公司与账户页的「期初余额」列不要了

- **现象**：#23 改完后表格是「当前余额（实际）＋期初余额」两列金额，期初余额对日常使用没意义（只在新开账户/接手旧账时才关心），还容易被误当成当前余额。
- **解决**：删掉期初余额列（含期初日期小字），表格回到「类型 / 账户名称 / 币别 / 银行 / 账号 / 当前余额（实际）/ 流水数」；期初余额与期初日期仍然只在「编辑账户」弹窗里维护。
- **涉及**：`static/app.js`（`renderOrgs`）、`static/index.html`（2.15.5）
- **验证**：无头 Edge 实测表头 8 列无期初余额，控制台无报错。
- **提交**：本次

### 26. 日记账页看不到当前账户的账号，付款填单要来回切页面

- **现象**：日记账页只有账户名（下拉里是「中行澳门币存折户（MOP）」），要看/复制账号得跑去「公司与账户」或翻凭证，跑银行填单很别扭。
- **解决**：表格上方加一条「当前账户」信息条：`🏦 公司名 · 账户名 + 币别 + 账号（等宽字体、虚线框，点一下就复制）+ 📋 复制账号`，右侧带开户行。现金账户没有账号，就显示「现金账户（无账号）」；银行账户漏填账号时给「补账号」按钮直接打开编辑弹窗。复制用 `navigator.clipboard`，失败自动退回 `execCommand('copy')`（内网 http 也能用），按钮原地变「✓ 已复制」1.4 秒，不弹窗。
- **涉及**：`static/app.js`（`jrAccBar` / `copyText` / `copy-acct` 动作）、`static/style.css`（`.jr-acc-bar` 等）
- **验证**：副本库 + 无头 Edge：现金户显示「现金账户（无账号）」；切到「中行澳门币存折户」后条上出现 `账号 180101103448448`，点复制按钮变成「✓ 已复制」。

### 25. 金额带浮点尾巴：16718.060000002 这种位数过多的数字

- **现象**：某些金额会冒出十几个小数位（如 `16718.060000002`、`84.1399999999923`），账面上看像是「与实际不符」。
- **原因**：期初余额是导入时从 Excel 浮点数直接落库，二进制浮点存不下 0.01 就会带尾巴；再往后 `期初 + Σ借 - Σ贷` 一直是浮点累加。
- **解决**：
  - 备份后把 `accounts.opening` 全部归到 2 位小数（只有 2 个账户受影响）；
  - `/api/dashboard` 返回的 `book` / `bank_bal` / `pending_*` 一律 `round(...,2)`；
  - 前端加 `r2()`，期初余额、收入/支出输入框回填时先归整，避免把尾巴再写回库里。
- **涉及**：`app.py`（`dashboard`）、`static/app.js`（`r2`、`openAccModal`、`openEntryModal`）
- **验证**：`/api/dashboard?company_id=11` 返回 `310561.7 / 112185.93`，均为 2 位；库里 `opening` 桩查无超过 2 位的值。

### 24. 看板卡片户名和余额中间那行显示成「310561.69999999995 180101103448448」

- **现象**：总览看板的账户卡片，标题和余额之间那行丑得离谱——前半截是浮点余额、后半截才是账号；放大看到的 `310561.69999999995` 就是账户余额。
- **原因**：`/api/dashboard` 里 `accounts.append({**rowdict(a), 'bank': bank, ...})`，而 `accounts.bank` 这个列本来是「开户行名称」，计算出来的银行余额用了同一个键 `bank` 把它覆盖成浮点数。前端卡片副行写的是 `${esc(a.bank)} ${esc(a.account_no)}`，于是把余额当行名渲染出来（余额大数字那行读的也是 `a.bank`，所以看着还「对」）。
- **解决**：
  - 余额改用独立键 `bank_bal`，`bank` 恢复成行名；
  - 卡片副行按需求只显示账号（等宽字体，可选复制样式），没账号的现金户留空不占行；
  - 卡片大数字、`totalBank` 全部改读 `bank_bal`。
- **涉及**：`app.py`（`dashboard`）、`static/app.js`（`renderDashboard`/`accCard`）
- **验证**：南粤环保卡片依次为「中行澳门币存折户 / 180101103448448 / 310,561.70 银行余额（实际）」，无浮点尾巴。

### 23. 公司与账户页只有「期初余额」，看不到现在到底还剩多少

- **现象**：账户列表只列期初余额和流水数，要判断某个户现在有多少钱，必须点进日记账翻到最后一行；期初余额容易被当成当前余额误读。
- **解决**：
  - 新增 `GET /api/account_balances`：一条 SQL `LEFT JOIN entries` 按账户汇总，给出 `book`（含未兑现/未到账的账面）、`bank_bal`（实际）、`actual`（现金户取账面，银行户取实际）、`entry_count`；
  - 公司与账户表加「当前余额（实际）」列（加粗，负数标红），期初余额降为灰色小字并在下面带期初日期，流水数改用真实笔数（原来只有当前选中的账户才显示）；
  - 编辑弹窗保留改期初余额/期初日期；`期初日期（现金用）` 文案改成 `期初日期`。
- **涉及**：`app.py`（新接口）、`static/app.js`（`renderOrgs` 改 async、`openAccModal`）
- **验证**：副本库实测 29 个账户全部有余额，南粤科技葡币支票户「当前 513,547.37 / 期初 710,051.20 / 520 笔」，负数（-2,544.34）标红。

---

## 2026-12-01

### 23. 导出目录页还挂着「定期存款汇总」和「标签标记统计」两块

- **现象**：目录页在账户余额目录下面又跟了两块——「💰 定期存款（按存单到期日，不受日期范围筛选）」（笔数 / 本金折MOP / 最近到期日 / 已到期 / 30天内到期）和「🏷️ 标签标记统计」（十几个标签挨个列 0 笔）。给会计看账根本用不上：存单到期是出纳管资金的事，标签是内部作业标记。
- **原因**：#21 只清了「公司信息概览」和账页里的未兑现段，这两块漏在目录页末尾，属于同一类「管理看板信息混进账务导出」。
- **解决**：
  - 删掉整块定期存款汇总（含 `show_dep` 判断、`dates` 计算、到期/30天内计数）；
  - 删掉整块标签标记统计（含 `tag_rows` 的 LEFT JOIN 查询、三个 `tag_cond` 过滤）；
  - 顺手清掉因此变成死代码的资产合计链：`bank_mop` / `cash_kind_mop` / `dep_acc_mop` / `dep_mop` / `dep_asset_mop` / `asset_mop` / `n_flow` / `bank_accs`（#21 删概览后它们已无人引用）。
  - 目录页现在只剩：**账户余额目录 + 现金盘点**（有库存现金账户时）。
- **涉及**：`app.py`（`export_excel` 的目录页写入段）
- **验证**：副本库 5 家公司逐家导出全部 200 可打开，目录页文本中已无「定期存款　（按存单到期日」「标签标记统计」；多公司 zip 200（150KB）；单账页导出 200。实测某公司目录只剩「📇 账户余额目录」（9 列 + 7 个账户）与「💵 现金盘点」（4 条）。
- **提交**：本次

### 22. 定期存款点进去改不了本金和利率，点保存等于白改

- **现象**：定期存款页点某一行打开「编辑定期存款」，本金 / 年利率怎么改都存不进去，点「保存」页面一闪又回到原样，表格里的数字纹丝不动。
- **原因**：`openDepModal()` 里 `const updIt = ...` 声明在函数末尾，但编辑分支（前面）回填完表单后直接调用了 `updIt()`。`const` 在临时死区（TDZ）里被调用会抛 `ReferenceError`，这个异常发生在 `await api()` 之后，成了未处理的 Promise 拒绝，函数就此中断——**后面的输入监听、`form.submit` 监听全都没绑上**。于是点「保存」走的是表单默认提交（GET 当前地址），页面重载，输入的值全丢，看起来就是「数字改不了」。新增流程不经过那段回填，所以新增能存、编辑不能存。
- **解决**：
  - 改成「先把这条记录取回来，再开弹窗，直接带着值渲染」——去掉开空弹窗 + 异步回填的顺序坑，也顺手消除了「回填会盖掉用户刚开始输入的内容」的隐患；
  - `updIt` 提到 `form` 拿到之后立刻定义，所有调用都在定义之后；
  - 记录取不到（已被删 / 不属于当前公司）时直接提示并关闭，不再留一个空表单去 PUT 覆盖原数据；
  - 保存时提交按钮置灰显示「保存中…」，失败还原并弹出错误；
  - 到期日 `change` 也触发重算（原来手改到期日后总天数不跟着变）。
- **涉及**：`static/app.js`（`openDepModal`）、`static/index.html`（2.15.3）
- **验证**：副本库 + 无头 Edge 实测——编辑本金 3,516,066.49 → 4,000,000、利率 0.024 → 0.03，保存后弹窗关闭、库里已更新、刷新后表格显示 `4,000,000.00 / 3.00%`，控制台无报错；新增定期 1,234,567.89 / 0.0155 正常入库，到期日按 6M 自动推算，记录数 5 → 6。
- **提交**：本次

### 21. 导出的 Excel 对会计来说是「多余信息」：公司信息概览 + 未兑现/未到账

- **现象**：整份导出给会计核账用，首页却先铺一块「🏢 公司信息概览」（公司名称 / 账户数 / 本期流水 / 银行余额 / 库存现金 / 资产合计），目录里还有「未兑现支票」「未到账收入」两列、每张账页底部还有一整段「未兑现 / 未到账」明细——这些是出纳管资金才关心的，会计账上根本不过。
- **原因**：导出当初按「管理看板」的思路做，把资金管理和账务记录混在了一份文件里；`write_account_block` 固定输出已入账 + 未兑现两段，目录页也固定 11 列。
- **解决**：
  - 删掉整块「公司信息概览」（含 `bal_text`/`info_rows`/`asset_tail`），首页直接进「📇 账户余额目录」；
  - 目录页列收成 9 列：序号 / 账户名称 / 币别 / 银行 / 账号 / 期末余额 / 流水笔数 / 期间 / 明细（删「未兑现支票」「未到账收入」，后序列号左移）；
  - `write_account_block` 删掉「未兑现 / 未到账」整段（明细 + 收支合计 + 计入后实际余额两行），账页只留已入账；
  - 目录的「流水笔数」原来把 pending 也算进去，改成只计已入账（`n += 1` 移到 pending 判断之后）；
  - 标签统计删「其中未兑现/未到账」列，SQL 加 `COALESCE(e.pending,0)=0`，笔数与账页对齐；
  - 抬头「余额口径」改为「只含银行已入账流水（未兑现 / 未到账不导出）」，账页分组行同口径；
  - `dates` 原定义在删掉的概览块里、后面定期汇总还要用，已移到「定期存款汇总」段前。
- **涉及**：`app.py`（`export_excel` 的 `write_account_block`、目录页、标签统计、抬头文案）
- **验证**：副本库导出 5 家公司 + 多公司 zip 全部 HTTP 200 且可打开；目录页无「公司信息概览」「未兑现支票」「未到账收入」，7 张账页均无未兑现段；账页明细行数与库里已入账笔数一致（组合分录会展开成多行，如 24 笔 → 25 行）。
- **提交**：本次

### 19. 未兑现 / 未到账的日期一直停在开票日，越拖越旧

- **现象**：待兑付的支票挂在「未兑现 / 未到账」段里等银行过账，日期还是开票那天的（11-05、11-10…），过几天再看还是一堆旧日期，分不清哪笔是「今天要处理的」；改个备注、改个金额，日期也不会动。
- **原因**：`date` 完全是用户填什么就存什么，`pending` 只是另一个独立字段，两者没有任何联动；标记未兑现的 `PUT /api/entries/<id>/pending` 也只改 `pending` 不动日期。
- **解决**：定一条硬规则——**只要处于待兑付状态，账上日期一律等于今天**，写入层强制，三条写入路径统一：
  - `pend_date(pending, d)`（`app.py`）：`pending` 为真直接返回今天，新增 / 编辑 / 合并三条路径都过一遍；
  - `toggle_pending()`：标记为未兑现的同时把 `date` 写成今天；
  - `sync_pending_dates()`：`/api/bootstrap` 每天第一次被调用时，把全部 `pending=1` 的日期刷成今天（带日期记忆，一天最多写一次），跨天不重启也能自动跟上；
  - Agent 写入（`agent_write.py` 的创建 / 修改两处）同样过 `pend_date`；
  - 前端：新增 / 编辑弹窗里勾上「未兑现 / 未到账」，日期框立即锁成今天并置灰只读，标签旁给出「未兑现/未到账，自动用今天」；取消勾选恢复原来填的日期；提交时再强制一次。
- **涉及**：`app.py`（`pend_date`、`sync_pending_dates`、`bootstrap`、`add_entry`、`upd_entry`、`toggle_pending`、合并）、`agent_write.py`、`static/app.js`（`openEntryModal`）、`static/style.css`（`.inp.locked`）
- **验证**：副本库接口自测 6 项全过（新增未兑现 = 今天、改备注仍今天、已入账保留原日期、标记未兑现 = 今天、取消未兑现不回退、已入账可自由改日期）；Edge 无头浏览器实操：勾选后日期 `2026-12-01` 且 `readOnly=true`，保存后库里也是今天。存量 19 笔已归一（备份 `data/backups/journal_20261201_1149_penddate.db`）。
- **提交**：本次

### 20. 改完一笔流水，日记账刷回第一行

- **现象**：日记账滚到下面改某一笔（尤其是最后一笔），一点保存整页重画，滚动条「啪」地回到表格顶部，得重新滚下去找刚才那笔。
- **原因**：保存后走 `reloadJournal()` → `renderJournal()` 整块替换 `#content` 的 HTML，`.tbl-wrap` 是新建的 DOM 节点，`scrollTop` 天然归零；`refreshAfterWrite()` 里本来有保滚动位置的逻辑，但保存流水这条路径没走它。
- **解决**：`reloadJournal(focusId)` 先记下 `.tbl-wrap` 的 `scrollTop` 和窗口 `scrollY`，重画后立刻恢复，并在下一帧（行高稳定后）再补一次；传 `focusId` 时用 `scrollIntoView({block:'nearest'})` 把刚改的那笔拉进视野——本来就在视野里就不动，不会平白跳走。保存成功后传 `saved.id`，删除 / 合并不传。
- **涉及**：`static/app.js`（`reloadJournal`、`openEntryModal` 保存回调）
- **验证**：Edge 无头浏览器实测 510 行流水，滚到最底（`scrollTop 39337`）改最后一笔并保存，重画后 `scrollTop 38689`（只微调到最后一行完整可见），未回到顶部；控制台无报错。
- **提交**：本次

---

## 2026-11-23

### 18.「做账 / 是的 / 记录」还是被判成只读轮次，用户被迫反复「补一句动作」

- **现象**：#16 修完「确认」之后，同一类问题换个说法又出现。会话里：用户发两张回单说「做账」→ AI 反问是哪个账户；用户回「是的」→ AI 列出两笔、要求「回复一句『记上这两笔』」；用户又发四张回单，AI 汇总 6 笔 32,690.83；用户回「记录」→ AI 仍然只核对、不落库，说「一笔都还没有真正写入账本」。模型自己的思考里写着：「本轮工具清单只有读工具，写入工具没挂上」。
- **原因**：仍是 `route_intent()` 的关键词白名单。「做账」「是的」「记录」「写入」「6 笔全记」都不在 `_RE_WRITE`（只收 `记一笔/记一下/帮我记/补记/入账/录入…`），`_RE_AFFIRM` 里也只有「确认/确定/开始/照这个…」。这些短句既无动词命中、又无数据词，于是全落到 `context` → 写工具整层剥掉。**根因不是漏了哪个词，而是「靠动词白名单猜意图」这个做法本身**：用户每换一种说法就要踩一次。
- **解决**：判定反过来——有上下文（会话事实或前端带的历史）且 `len(t) <= 14` 的短句，除取消 / 能力询问 / 纯寒暄外一律按 `agent` 轮，挂全工具，不再猜动词。长句仍走原来的关键词路由。
- **涉及**：`agent_core.py`（`route_intent`）
- **验证**：有上下文时「做账 / 是的 / 记录 / 写入 / 6 笔全记 / 确认」全部 → `agent`；「好 / 谢谢 / 你能做什么」仍 `direct`；「算了」仍 `context`；无上下文的新会话短句不升级（该问账户还得问）。`tools/test_agent_print.py` 36 项、`_perm_selftest.py` 全通过。
- **提交**：本次

### 16.「确认」之后 AI 说自己没有写入通道，只能让用户手工记

- **现象**：完全访问模式下，AI 上一轮把方案说清楚了（删 2 笔 + 补记 2 笔），用户回一句「确认」，AI 却答「我当前可用的工具只有查询、汇总、导出、打印模板，没有删除流水和起草记账的写入通道」，连续两轮都不肯动手；界面顶部还标着「基于已有结果」。
- **原因**：不是权限问题（`/api/agent/mode` 返回 `full`），是**意图路由把这一轮判成了 `context`**。
  - `route_intent()` 只看关键词：`_RE_WRITE`（写入动词）没命中、`_RE_DATA`/`_RE_AGG`（数据词）也没命中、句子又短（≤30 字），于是落到「基于已有结果」分支，返回 `tools: []`。
  - `run_agent_stream()` 里只有 `route['mode'] == 'agent'` 才 `pick_tools(None, True)`（全工具）；`context` 走 `pick_tools(..., False)`，`allow_write=False` 会把 `WRITE_NAMES` 里的工具整层剥掉，只剩 20 个读工具（查询 / 聚合 / 导出 / 打印模板）——和 AI 自述的工具面完全一致。
  - 同理「把这两笔删了重记」「好的，开始吧」也只被判成 `context`：`_RE_WRITE` 只认「删掉 / 删除」，不认「删了」「重记」。
  - 另外提示词里只写了「当前是完全访问模式」，没说「这一轮没挂写工具」，模型只能把「这一轮没有」升级成「我永远没有」。
- **解决**：
  - 新增 `_RE_AFFIRM`（确认 / 确定 / 同意 / 没问题 / 开始 / 执行 / 照这个 / 就这样 / 按你说的 …）+ 判据：`len(t) <= 16` 且 `has_pending or has_facts`（有草稿或上下文里已有查询结果）且不是取消 / 能力询问 / 寒暄，就按 `agent` 走，挂全工具。
  - `_RE_WRITE` 补「删了 / 删一 / 重记 / 重新记 / 再记一遍 / 再做一遍」。
  - `perm_block(has_write)` / `build_system(..., has_write=)`：把「这一轮有没有写工具」告诉模型。`full` 模式下若是查询轮次，明确写「是轮次裁剪，不是权限关闭，别自称没有写入通道，请用户补一句带动作的话」。
  - `run_agent_stream()` 里先算工具面、再拼提示词（原来顺序反了，提示词拿不到这个信息）。
  - 会话事实缓存只在内存，重启即空；路由判据改成「有事实缓存**或**有前端带上来的历史」就算有上下文，否则重启后一句「确认」照样被降级。
- **涉及**：`agent_core.py`（`_RE_AFFIRM`、`_RE_WRITE`、`route_intent`、`perm_block`、`build_system`、`run_agent_stream`）
- **验证**：`route_intent('确认', has_facts=True)` → `agent`；「好的，开始吧」「照这个执行」「把这两笔删了重记」→ `agent`；「我是谁」仍 `context`、「好的」仍 `direct`；`agent` 轮 47 个工具含 `propose_entry`，`context` 轮 20 个读工具。
- **提交**：`b50218f`、`3027bfd`

### 17. 只读模式能跑技能 → 技能里的写工具照样落库

- **现象**：只读模式下 `run_skill` 仍在下发，技能步骤里如果编排了 `manage_*` / 导入类工具，会绕过模式闸门执行；`delete_skill` 也能删盘上的技能文件。
- **原因**：`WRITE_NAMES` 漏了 `run_skill`、`create_skill`、`delete_skill`（只收了 `run_script`、`check_script`）。
- **解决**：三个名字补进 `WRITE_NAMES`；顺手修 `_perm_selftest.py`——它在临时数据目录里没写 `agent_perm.json`，会落到默认 `ask` 模式，「直写」断言必挂，现在先把 `{"mode":"full"}` 写进隔离环境。
- **涉及**：`agent.py`（`WRITE_NAMES`）、`_perm_selftest.py`
- **验证**：只读池 20 个工具，无任何 `WRITE_NAMES` 成员；`tools/test_agent_print.py` 36 项全过；`_perm_selftest.py` 全部断言通过（全程在临时目录，不碰 `data/journal.db`）。
- **提交**：本次

---

## 2026-11-19

### 10. 票据打印预览太小，A4 单子看不清（加缩放）

- **现象**：并入后的打印视图在 1366×768 这类笔记本上，A4 汇款单只占约 290px 宽，银行栏位的小字完全辨认不出来，只能靠猜着拖。
- **原因**：`pFit()` 的可用高度写死成 `min(720, innerHeight - 290)`，并且取 `min(宽比, 高比)`——屏幕一矮，A4（297mm 高）就把比例压到 0.36 左右；默认只能「整页」，没有别的选择，也没法手动放大。
- **解决**：
  - 默认改成**适应宽度**（`zoom:'w'`），高度方向交给容器滚动，A4 在 1366 屏上从 36% 提到 84%，小字可直接读。
  - 顶部加缩放条：`− / 适宽 xx% / ＋ / 整页 / 1:1`；`+ −` 每档 ×1.2，范围 15%–400%；点百分比回到适宽。
  - 画布内支持 **Ctrl（⌘）+ 滚轮**缩放；窗口 resize 后 120ms 防抖重算。
  - 布局配合：`.print-stage-wrap` 改 `justify-content:flex-start` + `#printStageWrap{margin:0 auto}`。原来用 `justify-content:center`，放大溢出时左半边会被裁在可视区外、滚不到；`margin:auto` 在溢出时自动归零，左边缘始终可达。容器加 `max-height:calc(100vh - 250px)`，滚动发生在画布内，工具条不被顶走。
  - 打印不受影响：`@media print` 里 `#printStage{transform:none!important}`、`.print-stage-wrap{max-height:none}`，缩放只是预览态。
  - **常量坑**：`P_PXMM` 必须是 `96/25.4`（≈3.7795 px/mm），写成 `25.4/96` 会让 `kw` 放大 14 倍、被 1.6 上限截住，表现出来就是「适宽 160%」但纸只占屏幕一半、还往右溢出。
- **涉及**：`static/app.js`（`P_PXMM` / `pFit` / `pZoom` / 缩放条 / Ctrl+滚轮 / resize）、`static/style.css`（`.pz*`、`.print-stage-wrap`、`#printStageWrap`、打印态重置）、`static/index.html`（版本 2.15.0）
- **验证**：1366×800 下 A4 适宽 84%（纸宽 668px / 容器 712px）、整页 45%、1:1 纸宽 794px；121% 时拖 40px = 8.7mm（与 `25.4/96/scale` 换算一致）；Ctrl+滚轮 121%→101%；缩放后打印 PDF MediaBox 仍是 594.96×841.92pt（210×297mm）。
- **提交**：本次

### 9. 独立的「打印模板」工具并入 BI，并且 Agent 能开票

- **现象**：桌面那个 `打印模板.html` 是个单文件工具，5 套票据（澳门支票、香港支票、请款单 A4 横、汇款申请书 A4、中银汇款单 A4）全靠浏览器 localStorage 存，换台机器就没了；AI 看不见也碰不到，想「照这笔支出开一张汇款单」只能手工再录一遍。
- **原因**：
  1. 单文件内嵌了 5 张 base64 底图，HTML 1.06MB，每次打开都要解析；模板数据只活在浏览器里，没有服务端。
  2. 它自带一套 `TPLAgent.exec()` 前端 API（list/create/update/setValues/…），但只能在页面里跑，后端拿不到。
  3. BI 的 Agent 工具面里完全没有票据这一块。
- **解决**：
  - **底图与字段抽出来**：`tools/extract_print_assets.py` 从旧 HTML 里把 5 张底图写成 `static/print-assets/*.jpg`、把 5 套字段定义（8 / 8 / 9 / 20 / 45 个字段，坐标即已校准值）写成 `print_seed/templates.json`。底图走 `/api/print/bg/assets/<file>`，可缓存，页面不再吞 1MB base64。
  - **服务端存储**（新 `print_tpl.py`）：`data/print/templates/<id>.json` 一套模板一个文件，`data/print/bg/` 存用户上传的底图，首次启动按种子灌入（已有模板则不动，避免覆盖人工校准的坐标）。接口 `GET/POST /api/print/templates`、`GET/PUT/DELETE .../<id>`、`.../records`、`.../values`、`.../fields`、`POST /api/print/bg`、`POST /api/print/import`（吃旧工具 `TPLAgent.export()` 的 JSON，dataURL 底图自动落盘，同名覆盖）。
  - **金额大写两端一致**：`print_tpl.to_chinese_amount` 与前端 `pWords` 逐字对齐（含「肆角整」这种末位补整规则）；派生字段不落库，读取时按金额来源现算，避免改了金额忘了同步大写。
  - **前端视图**（`app.js` 的 `renderPrint`）：BI 内新页面「🖨️ 票据打印」，左侧字段面板（值 / 类型 / X / Y / 字号 / 显示开关），右侧画布拖拽定位、双击勾选、A± 调字号；改完 600ms 防抖整份 PUT，状态显示「已保存 hh:mm」。`@page{size:Wmm Hmm;margin:0}` 随纸型动态注入——**缺这条浏览器会按 Letter/A4 出纸，票据必然错位**（第一版就漏了，PDF MeasureBox 直接是 612×792）。
  - **Agent 工具**（新 `agent_print.py`，9 个）：`list_print_templates` / `get_print_template` / `get_print_record` 只读；`create_print_record`（可传 `from_entry_id`，按字段名关键词把日期、收款人、金额、摘要带进去，对不上的列进 `need_input` 交人补）/ `update_print_record` / `delete_print_record` / `update_print_field` / `create_print_template` / `delete_print_template` 为写。
  - **权限**：写工具进 `agent.WRITE_NAMES`（只读模式不下发），并复用 `agent_admin._need_confirm` 出审核卡，`module='agent_print'`。四档语义：ask 全部出卡、auto 放行 create/update 但 delete 仍要确认、full 直写。坐标改动单次限幅 ±3mm、字号 ±0.5mm——AI 只有数字，看不出文字是否压到印刷字上。
  - **打印的边界**：浏览器不允许后台静默出纸，所以不给 Agent「打印」工具。工具返回 `#print/<模板id>/<序号>` 深链接，前端 `agentOpenLink` 新增 `print:` 分支，点开即待打印状态，最后 Ctrl+P 由人按。
- **涉及**：`print_tpl.py`（新）、`agent_print.py`（新）、`print_seed/templates.json`（新）、`static/print-assets/*.jpg`（新）、`tools/extract_print_assets.py`、`tools/test_print.py`、`tools/test_agent_print.py`（新）、`app.py`、`agent.py`、`static/app.js`、`static/style.css`、`static/index.html`、`.gitignore`
- **验证**：接口自测 43 项、Agent 工具自测 36 项全通过（副本数据，不碰真实库）；Playwright 实测三种纸型：90×275mm（支票横放顺时针）、210×297mm（A4）、拖拽 40px → 15.5mm 且落库持久、底图上传可用、打印 PDF 无侧栏无底图只有票面文字。
- **提交**：本次

### 8. 想用 fsc-boe-extract 这类要跑脚本的技能，还要能 / 调用

- **现象**：① 在 WorkBuddy 里写好的 `fsc-boe-extract`（接管 Edge 抓共享中心报账单）搬不进本系统；② 技能与 MCP 只能点 🧩 弹窗看，弹窗还挡住页面；③ 想在输入框打 `/技能名` 直接调用。
- **原因**：
  1. `agent_skill.py` 只认「按顺序调已注册工具」的声明式 JSON，跑不了需要起进程、等人扫码登录的活；而且技能只从 `data/skills/*.json` 读，不认目录形式。
  2. 🧩 走的是通用 `openModal`，天生覆盖主页面。
  3. 完全没有斜杠命令的解析。
- **解决**：
  - **技能分两种**：`steps`（流程型，原样保留）与 `guide`（说明型：一段 Markdown + 可选 `scripts/`）。说明型 `run_skill` 只回手册正文，不执行任何东西。
  - **技能目录**：新增仓库内 `skills/`（随代码发布、只读），`data/skills/` 为用户技能，同 id 用户覆盖内置；支持 `<id>/skill.json` 目录结构。内置技能禁止删除（接口返 400）。
  - **脚本执行器**（新文件 `agent_script.py`）：只能跑 `skills/<id>/scripts/` 下、扩展名在 `.py/.sh/.bat/.cmd` 白名单内的文件，`realpath` 必须落在该目录内（越界直接拒）。默认后台跑，返回 `job_id`，`check_script` 轮询日志尾部并支持终止——抓单据含「等用户登录」的阻塞，前台会把整轮对话卡死。参数里的 `{data}` 替换成系统数据目录绝对路径。
  - **权限**：`run_script` / `check_script` 进 `agent.WRITE_NAMES`，只读模式不下发；工具内部再查一次 `allow_write_tools()`；流程型技能里 `BLOCKED` 掉，脚本只能由主对话明着起。
  - **搬入 fsc-boe-extract**：`skills/fsc-boe-extract/`（skill.json + SKILL.md + 5 个脚本 + 字段对照表），`when` 写用户原话，`run_fsc.py` 用 `--out {data}/imports/fsc --work-dir {data}/fsc_profile` 保证产物与登录态都落在数据目录。
  - **斜杠命令**：输入框打 `/` 弹出技能列表（↑↓ 选、Enter/Tab 填入、Esc 收起，模糊匹配 id/名称/触发场景）。后端 `expand_slash()` 把 `/id 后面的话` 改写成一句明确指令再交给模型，不引入「当前激活技能」这类隐藏状态。
  - **面板改内嵌**：能力面板从 `openModal` 改成抽屉内 `.agent-cap` 滑出层（`agentCapOpen/agentCapClose`），只占 Agent 自己的宽度；输入框左侧新加 🧩 按钮，与头部入口同一个动作。
- **涉及**：`agent_script.py`（新）、`agent_skill.py`、`agent_core.py`、`agent.py`、`skills/fsc-boe-extract/**`（新）、`static/index.html`、`static/app.js`、`static/style.css`、`.gitignore`
- **提交**：本次

### 7. Agent 面板挡页面、点链接就把对话关了、看不到技能、没有 MCP

- **现象**：四个问题——① 打开助手后右侧像被盖住，主页面表格挤成一条；② 点回答里的流水链接，助手整个收起，回来还得重新找会话；③ 不知道 AI 到底存了哪些技能；④ 只能用它内置的 36 个工具，接不了外部 MCP。
- **原因**：
  1. 抽屉是 `position:fixed` 靠 `#main{margin-right}` 让位，但打开后没有触发 `resize`，图表按旧宽度画、表格列被压；窄屏更直接 `width:100vw` 全覆盖。
  2. `agentOpenLink()` 第一行就是 `agentClose()`，作者当时以为要"先收起抽屉让页面露出来"。
  3. 技能只存在 `data/skills/*.json` 里，除系统提示词注入给模型外，界面上没有任何入口。
  4. 完全没有 MCP 客户端。
- **解决**：
  - **让位布局**：默认宽度 400px；打开/关闭后 `agentRelayout()` 延时触发一次 `resize`，图表与表格按新宽度重排；`<900px` 改成半宽抽屉（`min(94vw,560px)`）+ 半透明遮罩，点遮罩才关，不再整屏糊住。统一改名「Agent」。
  - **链接弹窗**：`agentOpenLink` 去掉 `agentClose()`。`entry:` / `journal:` 改为 `agentPeekEntry` / `agentPeekAccount` 只读弹窗（新增 `/api/agent/peek/entry/<id>`、`/api/agent/peek/account/<id>`），带「在日记账中打开」；`dashboard` / `deposits` / `cash` 只切主区域页面，Agent 保持打开；附件与外部链接走新标签页。
  - **能力面板**：助手头部加 🧩，弹窗分「技能 / MCP」两个 tab。技能列出名称、触发场景、步骤链，支持「用一下」（把指令填进输入框）和删除；新增 `GET /api/agent/skills`、`POST /api/agent/skills/<id>/delete`。
  - **MCP 客户端**（新文件 `agent_mcp.py`）：stdio 子进程 + JSON-RPC 2.0 逐行，`initialize → notifications/initialized → tools/list → tools/call`，支持分页 `nextCursor`；工具命名 `mcp__<server>__<tool>`，在 `pick_tools` 里并入工具面（只读模式不下发），`run_tool` 按前缀分流，`build_system` 注入已连接工具清单。懒连接 + 失败 60 秒冷却 + 启动后台预热，任一服务器起不来不影响对话。配置存 `data/mcp.json`，接口 `GET/POST/DELETE /api/agent/mcp` 与 `POST /api/agent/mcp/<name>/connect`。
- **涉及**：`agent_mcp.py`（新）、`agent_core.py`、`app.py`、`static/index.html`、`static/app.js`、`static/style.css`、`docs/ISSUES.md`
- **提交**：本次

### 6. AI 有些操作没经过我审核就直接改了

- **现象**：让 AI 删公司、删账户、改期初余额，它说一句「已删除」就真删了，用户全程没看到确认；记账、改账、建账户更是一直直接落库，没有任何提示。
- **原因**：两处设计漏洞叠加。
  1. `agent_perm.py` 只有 `auto / confirm` 两个值，且默认 `create/update/admin = auto`——记账、改账、日常维护全部直接写，用户看不到草稿卡。
  2. 更严重的是 `agent_admin.py` 的 `_need_confirm` 返回的 note 写着「**他已经明确说确认时，立刻带 confirm=true 重新调用一次**」。`confirm` 是模型自己填的参数，等于**模型自己确认自己**：它判断「用户大概同意了」就直接执行，用户根本没点过任何按钮。
- **解决**：改成四档访问模式，闸门收到服务端。
  - **四档**：`readonly` 只读（写工具根本不下发）/ `ask` 逐条确认（所有写入出草稿卡，默认）/ `auto` 自动写入（记账改账日常维护直接写，删除·导入·删公司账户仍要确认）/ `full` 完全访问（任何操作直接执行）。存在 `data/agent_perm.json` 的 `mode` 字段，改完即时生效。
  - **只有 `full` 接受模型自带的 `confirm=true`**：`_approved(args)` 同时要求 `confirm` 与 `can_bypass()`，其他模式一律生成审核卡。
  - **审核卡只能人点**：高危操作改成 `add_proposal(kind='admin', danger=True)`，前端渲染成带「我已核对」勾选的卡片，确认动作走 `/api/agent/proposal/<pid>/confirm`。模型没有这条通路。
  - **防止伪造内部标记**：`run_tool` 和 `skill.run` 在注入 `__sid` 前先剥掉模型传来的所有 `__*` 键，否则模型传 `__approved=true` 就能跳过审核。
  - **新增接口**：`GET/POST /api/agent/mode`；助手右上角加模式选择器（只读灰 / 确认蓝 / 自动绿 / 完全访问红），切到完全访问时弹二次确认。
  - `merge` 此前不在任何策略表里，一直是「永远确认」，这次归入 `auto/full` 的直写范围。
  - 老格式 `{"create":"auto",...}` 读到时按松紧自动迁移成对应 mode，不让人升级后行为突变。
- **涉及**：`agent_perm.py`（重写）、`agent_admin.py`（`_approved` / `_need_confirm` / 7 处 gate）、`agent_write.py`（`_apply_admin`、`apply_proposal` 分发、`_ui` 带 impact）、`agent_core.py`（`pick_tools` 只读过滤、模式接口、`run_tool` 剥键）、`agent_extra.py`（删附件走审核卡）、`agent_skill.py`（剥键）、`prompts/agent_system.md`、`static/index.html`、`static/app.js`、`static/style.css`
- **提交**：本次

### 5. 聊到第 13 轮，前面说过的全没了

- **现象**：长对话里用户说「就按刚才那个口径」「把前面那三笔再算一遍」，模型答非所问，因为它根本看不到那些内容。
- **原因**：`agent_core.py` 只有 `for h in (history or [])[-12:]`——第 13 轮往前的内容直接蒸发，连摘要都不留。
- **解决**：新增 `compact_history()`：最近 12 条保留原文，更早的每轮压成一行（用户问题 70 字、回答 90 字），最多 8 行，头部标一句「更早还有 N 轮」。摘要末尾固定带一句「具体数字一律以重新查询为准」，避免它拿压缩过的旧数字下结论。会话事实缓存（`SESS`）继续负责数字，两者分工不重叠。
- **涉及**：`agent_core.py`（`compact_history`、`run` 里的历史装配）
- **提交**：本次

### 4. 附件只能看不能管

- **现象**：让 AI「看看这笔的发票在不在」做不到；发现挂错了附件，也只能让用户自己去页面删。
- **原因**：`/api/entries/<id>/attachments`、`/api/attachments/<id>` 两个接口没包成工具。
- **解决**：`agent_extra.py` 补两个工具
  - `list_attachments(entry_id|company_id|att_id)`：返回文件名、大小、上传时间、所属流水，带 `attachment:<id>` 链接可直接打开；
  - `delete_attachment(att_id, confirm)`：两段式，第一次只返回 `impact`（哪个文件、挂在哪笔流水上、删除不可恢复），用户明确同意后带 `confirm=true` 重调。删除复用 `app.del_attachment` 视图，走同一把写锁，不重写删文件逻辑。
  - 两个都进 `WRITE_NAMES`（删除是写操作），只读轮次不给。
- **涉及**：`agent_extra.py`、`app.py`（绑定 `del_attachment`）、`agent.py`
- **提交**：本次

### 3. 同一套活每次都要重新交代一遍

- **现象**：月末体检这套查询前后做了三次，每次都得把「查未兑现、查待跟进、按公司」重新说一遍；让 AI「记住这个流程」也做不到。
- **原因**：系统没有任何「把一串动作固化下来」的机制，只有 36 个原子工具。
- **解决**：新增 `agent_skill.py`
  - skill 存成 `data/skills/<id>.json`（声明式步骤，不是代码）：`{tool, args, as, label}` 按顺序执行，支持 `${参数名}` 占位与 `${步骤.字段}` 引用前一步结果；
  - 四个工具：`create_skill` / `run_skill` / `list_skills` / `delete_skill`；
  - **硬边界**：skill 只能调已注册工具，`BLOCKED` 禁掉自己（防递归），不能写代码、不能算数、不能碰数据库。需要 if/循环/计算的需求不做成技能，直接对话；
  - 注入只给 id / 名称 / `when`（最多 12 条），完整步骤留在文件里，不占上下文；
  - 缺参数时直接返回「需要哪个参数、要什么」，不静默失败。
- **涉及**：`agent_skill.py`（新）、`agent.py`、`agent_core.py`（`skill_block`）、`prompts/agent_system.md`
- **提交**：本次

### 2. 合并流水后，会话里缓存的余额/流水不失效

- **现象**：让 AI 合并两笔之后紧接着问余额，它仍然引用合并前的数字；而且**纯查询**的对话轮次也会把「合并」这个写工具挂上来。
- **原因**：`propose_merge_entries` 是写操作，却漏在 `agent.py` 的 `WRITE_NAMES` 集合外。连带的三个后果：
  1. `pick_tools(allow_write=False)` 剔不掉它，只读轮次也暴露；
  2. `agent_core.py:736` 的 `if name in WRITE_NAMES` 判断不成立，auto 直写后不调 `sess_mark_dirty`，会话事实缓存全部保持「干净」状态；
  3. 工具摘要走错分支，合并结果只能显示成通用文本。
- **解决**：`WRITE_NAMES` 补上 `propose_merge_entries`，并在集合上方注明为什么它必须归位。
- **涉及**：`agent.py`
- **提交**：本次

### 1. 「导出 Excel」「有哪些还没跟进」这两类页面操作，AI 做不了

- **现象**：页面上有导出按钮和提醒弹窗，但让 AI「导出一份 Excel」「看看哪些还没签收」，它只能回「请到页面点导出」。
- **原因**：盘了一遍 `app.py` 的 39 个 `/api` 接口，有 28 个已经包成工具，缺的 5 个里有三个是**有独立产出物或独立语义**的：`/api/export/excel`、`/api/export/cash-counts`、`/api/notes/reminders`。其余两个（附件上传/删除）属于用户拖文件的行为，不需要 AI 代劳。
- **解决**：新增 `agent_extra.py`
  - `export_data(kind=journal|deposits|cash_counts|master, ...)`：**不重写导出逻辑**，在同一进程里用 `app.test_request_context` 调原来的视图函数取 Response 字节——`export_excel` 上千行，动它有把真实导出搞坏的风险。生成的文件落 `data/exports/`（保留 7 天自动清），返回可点的 `url:/api/export/agent/...` 链接；新增该下载路由，只开放 `data/exports` 目录。
  - `list_reminders(...)`：对应「备注非空 **或** 挂了标签」，比 `list_tags` 全——只有备注、没挂标签的那批以前完全查不到。返回 `breakdown` 区分「只有备注」「只有标签」。
  - 视图返回 JSON（`bad(...)`）时识别为错误，不会把 JSON 存成 xlsx；`send_file` 的 `direct_passthrough` 要先关掉才能取字节。
  - 前端 `mdInline` 增加 `/api/...` 相对链接规则，AI 在正文里写的下载链接可直接点。
- **涉及**：`agent_extra.py`（新）、`agent.py`、`app.py`、`prompts/agent_system.md`、`static/app.js`、`static/index.html`（v2.10.2）
- **提交**：本次

---

## 2026-11-18

### 4. 只改标签时，加一个标签会把原来的标签全清掉；卡片上也看不到原标签

- **现象**：AI 说「加个标签」，执行后这笔流水原来挂的标签没了；草稿卡上「标签」一栏的「改前」永远是空的。
- **原因**：`propose_update_entry` 只有 `tags` 一个参数，语义是**整套替换**；模型想「加一个」也只能传一个元素的数组，于是把其余标签冲掉。变更卡片里 `from` 直接写死 `''`。
- **解决**：
  - 新增 `add_tags` / `remove_tags` 两个参数（追加 / 移除），`tags` 仍是整体替换；
  - 先在库里读出当前标签，卡片按「原标签 → 新标签」显示；目标与现状相同时直接返回「已经是这些标签，没有需要改的」，不再生成空草稿；
  - `resolve_tags` 统一走新的 `_tag_names`（去重、支持逗号/顿号分隔）。
- **涉及**：`agent_write.py`（`_tag_names`、`resolve_tags`、`w_propose_update`、`propose_update_entry` 的 schema）、`prompts/agent_system.md`
- **提交**：本次

### 3. 待办提醒在每次刷新页面时都弹出来；刷新后还会丢页面/丢筛选条件

- **现象**：按 F5，或者 AI 改完账自动重画页面时，提醒弹窗又弹一次；有时候还回到别的页面、日期范围和搜索词没了。
- **原因**：
  - `boot()` 里只要有待办就 `openReminderModal()`，没有「本会话已经弹过」的判断；
  - 日记账的筛选状态只在 `switchView()` 时写 sessionStorage，改日期/搜索/标签后没有保存，刷新就丢；
  - 写后刷新走 `switchView()` 全量重画，表格滚动位置丢失，弹窗开着时还会把正在填的表单冲掉。
- **解决**：
  - 提醒改成 `sessionStorage` 记一次（`jb.remPopped`），一次会话只自动弹第一次，之后点侧栏按钮看（角标仍在）；
  - `viewStateSave()` 覆盖日记账全部筛选（账户/日期/预设/搜索/标签）和现金页日期，改一个存一次；
  - `refreshAfterWrite()` 记住并恢复表格滚动位置与窗口滚动；有弹窗开着时先挂起，关掉弹窗再画；
  - `switchView()` 返回渲染 Promise，刷新能等到真正画完再恢复位置。
- **涉及**：`static/app.js`（`viewStateSave`、`viewStateRestore`、`switchView`、`refreshAfterWrite`、`boot`、`closeModal`）、`static/index.html`（版本号 2.10.0）
- **提交**：本次

### 2. AI 查「10月薪资」只会查 10 月记账的流水；改完一笔后再说改另一笔就不动了

- **现象**：
  - 11 月记的「10月薪金」，让 AI 查「10 月的薪资」，它按记账日期 10 月去查，回「10 月共 8 笔」但列的是 10 月发 9 月工资，真正的 10 月薪资一条没出来；
  - 第一次给它挂标签能成，第二次说「另外那笔…也加上」它反问一堆，压根不查库。
- **原因**：
  1. `query_entries` 的 `date_from/date_to` 过滤的是 `entries.date`（银行流水日期），工具描述没讲清；命中 0 笔时也不给任何提示，模型只能得出「没有记录」。
  2. 意图路由 `_RE_WRITE` 只认「加标签/改成/删掉」这类固定说法，「也加上」「合并成一笔」不匹配 → 走 `context` 模式，**工具被清空**，模型想查也调不了，只能反问。这才是「一个对话只能调一次工具」的真身。
  3. 写入工具的执行结果也被塞进「本次会话已查到的数据」，一轮批量改 8 笔就把 8 条事实位占满，且提示词写着「别重复查」，下一轮模型直接拿旧清单断言「没有这笔」。
  4. 自动重画没人触发：权限是 `auto` 时工具直接落库，不产生草稿卡，前端拿不到「写完了」的信号，日记账一直显示旧标签。
- **解决**：
  - `query_entries` / `aggregate_entries`：`keyword` 支持多个词（逗号分隔，同时满足）、连带搜组合分录小明细；**按记账日期查成 0 笔时自动放开日期重查**，并把结果连同 `hint` / `date_filter_ignored` 一起返回，模型一次就能答对；
  - 系统提示词加「记账日期 ≠ 业务所属期」的硬规则和「不许拿旧清单断言没有这笔」；
  - `_RE_WRITE` 补齐标签类动作（加上/挂上/贴上/标上/去掉…）与合并类说法；`context` 模式从「不给工具」改成「给只读工具」兜底；
  - 写入结果不再进会话事实；写成功后给会话打「脏」标记，事实块会提醒「账本已改过，涉及具体流水请重查」；
  - 写成功时推一个 `refresh` SSE 事件，前端防抖后重画当前页；轮数上限默认 6 → 8，轮数用完且确实写了东西时，兜底文案改成「已写入 N 笔」而不是「没收敛」；
  - 提示词补「批量改同一个字段要在同一条回复里并行发起多个 propose_update_entry」。
- **涉及**：`agent.py`（`_kw_terms`、`_kw_sql`、`t_query_entries`、`t_aggregate_entries`、schema）、`agent_core.py`（`_RE_WRITE`、`facts_block`、`sess_mark_dirty`、`run_agent_stream`、`DRAFT_ONLY`）、`agent_write.py`、`prompts/agent_system.md`、`static/app.js`（`agScheduleRefresh`）
- **提交**：本次

### 1. 多笔钱只能一笔笔记，账上能汇总但看不到每笔是谁、导出也没法拆
- **现象**：发一次工资、付一批供应商，银行只出一条总金额，但实际是十几个人的钱。分开记 → 银行流水对不上笔数；合成一笔 → 明细丢掉，导出给财务还是"工资 10000"一行，看不出张三李四各多少。
- **原因**：`entries` 表一笔就是一行，没有「父记录 + 子明细」的层次；导出也是按 `entries` 逐行写，天然拆不开。
- **解决**：
  - **数据**：新增 `entry_items(id, entry_id, seq, description, party, amount, note)`，保持 `entries` 不动 —— 父记录的 `debit/credit` 恒等于明细合计，所以余额、合计、看板、现金账本、资金规划这些既有逻辑**一行都不用改**。明细金额存绝对值，方向（收/支）继承父记录。
  - **录入**：编辑弹窗加「🧩 多笔合记 / 小明细」块，可增删行（摘要 / 对方 / 金额）。有 ≥2 笔有效明细时，上方金额框自动同步成合计，保存时以合计覆盖 `entries` 金额；`debit`/`credit` 都为 0 直接报错「请先填收入或支出金额来确定方向」，避免出现 0 元组合。
  - **列表**：父行摘要后加徽标 `▸ 🧩 3 笔`，点开就地展开子行（淡蓝底、缩进、`①②③` 序号），余额列写 `·` —— 父行才是账上那一笔，子行不重复计算余额。
  - **导出**：`write_entry()` 增加 `item` 参数；`emit_booked()` 把一笔按明细拆成多行，逐行 `上一行余额 ± 本行金额`，**只在最后一行做真实余额校准**（`adj`），保证拆开前后期末余额分毫不差。月度分组的 `SUM` 范围和月末余额引用同步改成"展开后的实际行数"，否则会少算。
  - **配套**：删除流水/删除账户级联清理 `entry_items`；关键词筛选把明细摘要也算进 haystack（搜"王五"能整组带出来）；AI 删除分录时明细一并存入 undo，撤销时还原。
- **涉及**：`app.py`（`SCHEMA`、`entry_items_map`、`sync_entry_items`、`serialize_entries`、`add_entry`、`upd_entry`、`del_entry`、`_delete_account_db`、`export_excel`）、`agent_write.py`、`static/app.js`（`journalRow`、`itemRows`、`openEntryModal`）、`static/style.css`
- **提交**：本次

### 2. 已经分开记的几笔想合成一笔，没有入口；AI 也不会合并

- **现象**：先逐笔记了「付甲 3000」「付乙 2000」，事后想合成一笔 5000 + 两条明细，界面只能删了重录；问 AI「这几笔合并」，它只会说做不到。
- **原因**：上一版只做了「一笔 → 多条小明细」的录入方向，没有反向的「多条流水 → 一笔明细组」；`agent_write` 的工具集只有新增/修改/删除。
- **解决**：
  - 抽出 `merge_entries_db(db, ids, date, desc)` 给界面和 AI 共用：校验同一账户、同方向 → 明细铺平（本身带明细的先展开，避免层级被压掉）→ 新建父记录（合计金额）→ 附件改挂到新记录 → 删原几笔 → 返回撤销快照。
  - **界面**：工具栏「🔗 多选合并」进选择模式（行首复选框、选中行蓝底高亮、已选合计与方向校验），选 ≥2 笔点「合并选中」弹出确认窗——可改日期/摘要，列出将要变成明细的每一笔，确认后一个事务完成。
  - **AI**：新增 `propose_merge_entries` 工具（草稿卡 → 确认 → 执行，走正常权限策略）；`propose_entry` 补 `items` 参数，一句话就能记成组合分录（只给明细不给总额时自动按合计记账）。
  - **撤销**：`undo` 增加 `merge` 类型——删掉合成的那一笔、原几笔连标签和明细一起还原、附件改挂回第一笔。
- **涉及**：`app.py`（`merge_entries_db`、`/api/entries/merge`）、`agent_write.py`（`w_propose_merge`、`DEFS`、`apply_proposal`、`undo_write`、`_norm_sub_items`）、`static/app.js`（`jrSelectMode`、`openMergeModal`、`itemRows`、草稿卡 `merge` 标签）、`static/style.css`
- **提交**：本次

---

## 2026-11-17

### 1. AI 助手只能查账，动不了账本

- **现象**：让 AI 记账、改账，它只会生成草稿卡；公司、账户、标签、定期、汇率、盘点这些功能它完全不会用。工具还是按关键词裁剪挂载的，问"余额"时连聚合工具都挂不上。
- **原因**：写入层设计成「一律出草稿等用户确认」，且没有管理类工具；`agent.py` 里按路由关键词挑选工具子集。
- **解决**：
  - 新增 `agent_perm.py`，把权限拆成六档（`create` / `update` / `delete` / `import` / `admin` / `admin_danger`），每档可配 `auto`（直接落库）或 `confirm`（出草稿）。默认新增、修改、日常维护直写，删流水、批量导入、级联删除仍需人工确认。
  - 新增 `agent_admin.py`，补上公司、账户、标签、定期存款、汇率、现金盘点、备份、撤销写入等 14 个工具。
  - `agent.py` 不再按关键词裁剪，agent 模式挂载全部 26 个工具，由模型自选。
  - 直写会记 `wid` 并写 `data/agent_writes.jsonl`，可用 `undo_write` 回滚。
- **涉及**：`agent_perm.py`（新增）、`agent_admin.py`（新增）、`agent.py`、`agent_core.py`、`agent_write.py`、`prompts/agent_system.md`
- **提交**：`1aeea91`

### 2. 草稿卡看不到完整信息

- **现象**：草稿卡里摘要被截断到 40 字，对方、项目、备注、支票号、标签都看不到，想核对就得先去流水页翻。
- **原因**：`agProp` 渲染时对摘要做了 `.slice(0, 40)`，且没有承载其余字段的位置。
- **解决**：卡片标题栏改为可点，点一下展开整张卡：摘要不再截断，每笔下方补一排灰色字段块（对方、账户、币种、项目、备注、支票号、标签、兑现状态、流水号），空字段自动隐藏。展开/收起时不再把聊天区强制滚到底部。
- **涉及**：`static/app.js`、`static/style.css`
- **提交**：`1aeea91`

### 3. 待办提醒：改状态要跳页、看不到是否兑现、跳过去没有返回键

- **现象**：提醒列表只能点「查看流水」，跳转到日记账页弹窗改，改完没有返回键；列表里也看不出这笔到底兑现了没有。
- **原因**：提醒弹窗只做了跳转入口，`/api/notes/reminders` 也没返回 `pending`、金额、对方等字段。
- **解决**：
  - 接口补上 `pending`、`party`、`project`、`debit`、`credit`、`check_no`。
  - 列表每条右侧加徽章：绿色「已兑现」、橙色「未兑现」，并显示金额（收绿支红）。
  - 去掉跳转，改为就地详情弹窗，里面可直接「标记为已兑现 / 未兑现」，底部有「← 返回提醒列表」。
- **涉及**：`app.py`、`static/app.js`、`static/style.css`
- **提交**：`1aeea91`

### 4. 提醒详情里改不了标签和备注

- **现象**：点进详情，标签是一排彩色只读标签、备注是只读文字，只能看不能改。
- **原因**：详情弹窗把这两项按展示字段渲染，没有编辑控件。
- **解决**：标签改成可点选（选中带 ✓ 和深色描边），备注改成文本框，并加「＋ 新标签」可直接建标签。
- **涉及**：`static/app.js`、`static/style.css`
- **提交**：本次

### 5. 改标签被自动保存，窗口突然消失

- **现象**：点完标签还没想好，0.7 秒后自动落库了；如果同时没有备注，这笔直接退出提醒列表，详情窗莫名消失。用户点掉两个标签后，提醒从 24 笔变成 22 笔。
- **原因**：当时为了实现「改完自动存」，加了 700ms 防抖自动提交，标签点击立即触发。
- **解决**：取消自动保存。改标签、改备注都只做本地变化，只有点「立即保存」才落库；保存成功后关闭详情、回到列表。有未保存改动时点「返回」或「关闭」会先确认一句，避免静默丢弃。
- **涉及**：`static/app.js`
- **提交**：本次

### 6. 保存后的提示弹窗打断操作

- **现象**：清空标签和备注保存后，弹出浏览器 `alert`「已保存。这笔已无标签和备注……」，必须点「确定」才能继续。
- **原因**：用 `alert` 做结果反馈。
- **解决**：改成列表顶部一行浅绿色内联提示，3 秒自动淡出，不阻塞任何操作。
- **涉及**：`static/app.js`、`static/style.css`
- **提交**：本次

### 7. 每次保存完，列表滚回最顶部

- **现象**：在提醒列表往下翻到某笔，改完保存回来，列表跳回第一条，得重新往下滚。
- **原因**：保存后整块重绘 `modalBox`，新 DOM 的 `scrollTop` 归零；进详情时列表 DOM 已被替换，位置信息丢失。
- **解决**：用 `remScrollTop` 记住位置——打开详情前先存一次，重绘后还原（`scrollTop` + `requestAnimationFrame` 再兜一次）。从侧栏重新打开提醒时仍从顶部开始。
- **涉及**：`static/app.js`
- **提交**：本次

### 8. 待办提醒一屏塞不下，想按公司/标签折起来看

- **现象**：提醒多了以后（单家公司 20 笔、5 类标签）整个弹窗是长条，往下翻找某一类很费劲，想先看总量再看细节。
- **原因**：提醒列表只有「公司 → 标签组 → 流水」三层结构，全部默认展开，没有折叠能力。
- **解决**：
  - 公司行、标签组行的标题都变成可点：左侧加 `▸/▾` 三角，右侧加「收起／展开」胶囊，点一下就地折叠，不重绘整块，滚动位置不丢。
  - 顶部加「全部收起 / 全部展开」两个按钮；收起后总高度变小，自动回到列表顶部。
  - 折叠状态存在 `remFold`（`co` / `grp` 两个 Set，键为 `c<公司ID>`、`g<公司ID>|<标签键>`），保存备注、切换兑现状态后重绘仍保持原样。
  - 收起时标题行仍显示「笔数 · 币种金额 · 类数」，不用展开也能判断值不值得点开。
- **涉及**：`static/app.js`、`static/style.css`
- **提交**：本次

### 9. 现金管理、定期存款没有按公司分类

- **现象**：「全部公司」下现金页是 8 张卡片平铺、盘点表混在一起；定期表也只是多一列公司名，看不出哪几笔属于哪家，公司间也不好比较。
- **原因**：两个页面只做了「加一列公司」，没做分组；看板和日记账的账户面板早就有分组，这两页没跟上。
- **解决**：
  - 定期表：按公司插入分组行（公司名 · 笔数 · 各币种本金 · 折 MOP · 到到期提醒），点分组行收起/展开；分组后去掉多余的「公司」列与行内公司小标签。
  - 现金页：现金账户卡片按公司分组（每组小计折 MOP），盘点记录表同样按公司分组（笔数 · 币种 · 有差异张数），都可点标题收起。
  - 收起状态存在 `cashFoldCo` / `depFoldCo`（Set），收起只切 DOM 显示、不重绘，滚动位置不丢；单公司模式不显示分组头。
  - 「全部公司」下「＋ 新增定期」按钮改为禁用（和「＋ 新建盘点」一致），避免把 `company_id` 写成 `all`。
- **涉及**：`static/app.js`（`renderCash`、`renderDeposits`、新增 `cashCard`/`ccRow`/`depRow`/`toggleCoFold`）、`static/style.css`
- **提交**：本次

### 10. 日记账选了月份就看不到别月的待兑付；全部公司下编辑盘点单会把公司写成 all

- **现象**：① 待兑付（未兑现/未到账）跟着日期范围走，选「本月」就只剩本月的，上个月开出去还没兑的支票看不见，容易漏。② 「全部公司」下点开一张盘点单直接保存，`company_id` 会被写成字符串 `all`。
- **原因**：① `pendRows = rows.filter(pending)`，而 `rows` 已经过日期过滤。② `openCashCount()` 里 `company_id: S.company`，全部公司模式下 `S.company === 'all'`。
- **解决**：
  - 待兑付段改为「不看日期范围」：直接从该账户全部流水里取 `pending`，标签和搜索仍然生效；标题行标注「含全部月份（不随上方日期范围变化）」，不在所选期间的日期旁标「非本期」；合计行文案改为「截至 X 已入账余额，扣除全部待兑付后」。
  - 盘点单改用单据自己的公司：`coId = 单据.company_id ?? (isAllCo() ? null : S.company)`，账面余额查询和保存都用 `coId`。
- **涉及**：`static/app.js`（`renderJournal`、`journalRow`、`openCashCount`）
- **提交**：本次

### 11. Agent 不知道界面上选的是哪家公司

- **现象**：左上角切到粤澳新资源后再问「这个月支出多少」，agent 仍按南粤科技回答；它也不知道另外 4 家公司叫什么，得先反问或自己 list_companies 猜。
- **原因**：`agent_core._company_name()` 直接取 `companies ORDER BY sort, id LIMIT 1`，即永远第一家；前端请求体里也没带当前公司，系统提示词只有一句「当前默认公司」。
- **解决**：
  - 前端 `/api/agent/chat/stream` 请求体加 `company_id: S.company`（`'all'` 或公司 id）。
  - `_company_name()` 换成 `_company_block(company_id)`，注入三段：① 用户当前在界面选的是哪家（或「全部公司」）；② 全部公司清单（名称 + company_id + 账户数）；③ 跨公司规则（查询省略 company_id＝全部；点名别家直接查、不要叫用户切界面；写入必须落到具体账户，全部公司或同名账户时先问清；跨公司汇总用 data_overview / aggregate_entries 一次算完）。
  - 提示词模板把结尾那句「当前默认公司：{company}」改成独立的「九、公司与范围（每次都要遵守）」章节。
- **涉及**：`agent_core.py`、`prompts/agent_system.md`、`static/app.js`
- **提交**：本次

### 12. aggregate_entries 带 date_to 一定查不到数据

- **现象**：让 agent 统计「2026 年 1—12 月按月支出」，工具返回 0 笔；只给 date_from 就正常。
- **原因**：`t_aggregate_entries` 里 `add_num()` 把 date_from、date_to 都拼成 `e.date>=?`，结束日变成「不早于结束日」，自然没有记录。
- **解决**：拆开写，起始 `>=`、结束 `<=`。复测 2026 全年 1071 笔、11 月 46 笔，和 `query_entries` 计数一致。
- **涉及**：`agent.py`
- **提交**：本次

### 13. 同名账户会静默落到第一家公司的账上

- **现象**：「库存现金（人民币）」在 5 家公司都有，`resolve_account()` 拿到这个名字直接返回第一条（南粤科技），agent 若在「全部公司」下收到「记一笔到库存现金」就会写错公司。
- **原因**：精确匹配用的是 `for ... if kw == a['name']: return a`，命中第一条就返回，没有歧义判断。
- **解决**：改成先收集全部精确命中，`==1` 才返回；`>1` 返回「有多家公司都有同名账户，请说清是哪一家」并列出「公司名·账户(币种)」；包含匹配、找不到的提示也都补上公司名。提示词里同步规定：全部公司或同名账户时先问清楚，不能猜。
- **涉及**：`agent_write.py`
- **提交**：本次

---

### 14. 日记账两段（已入账 / 未兑现）不能收起

- **现象**：按月分类能收起月份分组，但「✅ 已入账」「未兑现 / 未到账」这两个大段没有折叠开关；一个月几十笔时，想直接看下面待兑付必须一路滚。
- **原因**：两段是写死的 `<tr class="group-row">` 静态标题，明细行没有段落标记，无法批量显隐。
- **解决**：
  - `journalRow(e, sec)` 输出 `data-sec="booked|pend"`，按月分组头与空态行也带同一标记；
  - 段头改为 `.group-row.foldable` + `data-action="jr-fold"` + `data-sec`，带 `▸/▾` 与右侧「收起／展开」胶囊；
  - `toggleJrSec(sec)` 用 `tr[data-sec=X]:not(.group-row)` 只藏明细，**段头、期初余额行、两段合计行始终保留**，收起后仍能看到「已入账合计」的收/支/余额和「未兑现合计」的扣除后余额；
  - 状态存在 `jrFold = {booked, pend}`，`renderJournal` 末尾回放一次，**切换日期范围/标签/搜索重绘后折叠状态不丢**；
  - 收起是就地切 `display`，不重绘，滚动位置不动。
- **涉及**：`static/app.js`（`renderJournal`、`journalRow`、`toggleJrSec`、`jr-fold` 事件）
- **提交**：本次

---

## 2026-11-17 之前

### 二次修改丢草稿、写入后不刷新、刷新回首页

- **现象**：让 AI 改上一张草稿会丢内容；写入后界面数据不刷新；刷新页面会跳回首页。
- **解决**：重调 `propose_update_entry` 时作废旧草稿；写入后即时刷新视图；记住当前视图。
- **提交**：`47f298b`

---

## 2026-12-04 桌面版打印工具并入 + 做账⇄打印双向打通

### 15. 票据打印换成桌面版最新编辑器，并与日记账双向接线

- **现象**：日记账里的「票据打印」还是 2026-11-19 那套左侧表单式界面，字段一个个手点坐标；桌面上独立的「打印模板.html」已经进化到整页编辑器（多页、底图对齐、导出 PDF），两边功能越差越远。
- **原因**：两套代码各自演进，打印侧只做了「模板 JSON 存服务端」，没有做「哪笔流水 → 哪张票」的联动。
- **解决**：
  - 把 `打印模板.html` 原样并入 `static/print/editor.html`（完整保留编辑器能力），新增 `static/print/jb-bridge.js` 作桥：①模板存盘顺手 `POST /api/print/sync`；②进来先用服务端模板覆盖本地；③与父窗口 `postMessage` 通信（`jb-ask / jb-fill / jb-switch / jb-print`）。
  - 编辑器里加 `window.__JB_READ__()` 只读快照（当前模板、记录、字段 + `map` 语义 + 当前值），外层不必解析 DOM。
  - `#print` 视图重做为 `.jbprint` 两栏：左「做账 ⇄ 打印」接线面板，右整页 iframe；旧版 `renderPrintLegacy` 保留不删，便于回退。
  - **做账 → 打印**：左栏选一条流水 → `POST /api/print/ai/pick`（人指定模板就只填字段，没指定就让模型挑）→ 桥把值写进票面；同时把该笔预填进左下「写回流水」区，存完是**更新**而不是新增。
  - **打印 → 做账**：票面填好后点「AI 判断」→ `POST /api/print/ai/book` 反推「记到哪个账户 / 收还是支 / 摘要」→ 填进草稿区，人确认后写库；票面本身就是凭证来源，`POST /api/entries` 复用同一套校验。
  - 出纸才记台账：监听 iframe 的 `afterprint` → `POST /api/print/link/jobs`，列表上打「已打过」标。
- **踩到并修掉的坑**：
  - 静态目录是 `static_url_path=''`（资源挂在根上），iframe 一开始写成 `/static/print/editor.html` 直接 404，正确是 **`/print/editor.html`**；编辑器里的 `jb-bridge.js` 也走相对路径 `/print/jb-bridge.js`。底图 `assets/x.jpg` 由桥转成 `/api/print/bg/assets/x.jpg`。
  - 字段联动语义（哪栏该填日期/收款人/金额/大写）在**四处**各有一份：`print_ai.py` 的 `RULES`、`app.js` 的 `JBP_RULES`、`jb-bridge.js` 的 `RULES`、模板 JSON 的 `map` 字段。约定 **`map='-'` 表示「这栏明确不联动」**（地址、SWIFT、国家这类编不得），空串才代表「没标过、可以按名字猜」。改规则必须四处一起改。
  - 大写/小写金额（`auto=words|figs`）一律不交给模型填，由编辑器自己算，模型只填其余栏。
- **涉及**：`print_tpl.py`、`print_ai.py`、`app.py`（`/api/print/link/*`）、`static/print/editor.html`、`static/print/jb-bridge.js`、`static/app.js`（`JBP` 模块）、`static/style.css`（`.jbprint/.jbp-*`）
- **提交**：本次

### 16. 新增流水的 AI 识别：备注、粘贴截图、一次多笔、汇总确认

- **现象**：上传单据识别只能一次一张、只能填一张表；用户想说明「这是9月租金」「这张回单里有两笔，分开记」没地方写；截了图得先存成文件再选。
- **解决**：
  - 后端新增 `POST /api/agent/parse-entries`（复数）：最多 8 个文件并行识别（线程池 3 路），带 `note` 人话备注，提示词明确「补充说明是权威信息，冲突时以说明为准」「明细表按行拆，最多 30 笔」「合计/小计行不算一笔」；返回 `{items:[...], errors:[...]}`，单张失败不影响其它张。
  - 前端 AI 区加备注框（`#aiNote`）+ 多选 + 拖拽 + 全局 `paste` 监听：剪贴板里有 `image/*` 就接住转成 File 上传（纯文字粘贴不劫持，照常进输入框）。监听器用 `window.__aiPaste` 先摘后挂，避免弹窗反复打开累积。
  - 只认出 1 笔 → 仍按老习惯直接填表单；认出多笔 → 不硬塞表单，进「汇总确认」弹层 `.aib-overlay`：**每页 6 行可翻页**、逐格改日期/摘要/对方/收支/金额/票号、单行勾选 + 全选、底部实时合计与「确认入账 N 笔」。
  - 批量入库走新增的 `POST /api/entries/batch`：**先逐条校验，任一条不合格整批拒掉**并告诉人是第几笔（避免只进一半还以为全进了）；通过则单事务插入，复用 `validate_entry_payload` / `sync_entry_items` / `set_entry_tags`，口径与单笔新增完全一致。
  - 入账成功后弹窗自动关闭并刷新列表，用新的浮动提示 `jfFlash()`（不阻塞、2.6 秒消失）报「已入账 N 笔」。
- **涉及**：`agent.py`（`ENTRY_PARSE_BATCH_PROMPT`、`parse_entries`）、`app.py`（`add_entries_batch`）、`static/app.js`（`aiParseEntry`、`openBatch`、`jfFlash`）、`static/style.css`（`.ai-note/.ai-items/.aib-*/.jf-flash`）
- **提交**：本次

---

### 17. 点流水「没反应」——其实是 iframe 404 + 桥静默失败 + 提示被裁掉

- **现象**：票据打印页右侧一片空白；点左侧流水毫无反应，也看不到 AI 过程。
- **原因**（三个叠加，任一都能让人以为"功能没做"）：
  1. **首页 HTML 被浏览器缓存**：`/` 走 `send_from_directory` 没带缓存头，`index.html` 里的 `?v=x.y.z` 一直停在旧版本，于是浏览器继续用旧的 `app.js`——里面 iframe 还写着 `/static/print/editor.html`（这个 Flask `static_url_path=''`，正确是 `/print/editor.html`）。当时代码已修，但用户刷新拿不到新 JS，看起来就是"改了没用"。
  2. **桥静默失败**：`jb-bridge.js` 的 `loadFromServer()` 末尾 `.catch(function(){ return -1; })` 把错误吞了，外层永远等不到 `jb-ready`，`JBP.ready` 一直是 `false`，`jbpFill()` 直接 `return`——点击等于没点。
  3. **提示被裁**：`#jbpMsg` 挤在标题栏里 `max-width:150px;text-overflow:ellipsis`，那句"编辑器还在载入"根本看不见。
- **解决**：
  - `/` 返回时强制 `Cache-Control: no-store, must-revalidate`，HTML 永远最新，版本号才起作用；
  - `loadFromServer()` 不再吞异常，错误一路抛到调用处；**取不到服务端模板也照样发 `jb-ready`**（编辑器自带 6 套内置模板能填能打印），并发 `jb-error` 说明原因；
  - 状态条改成**整行** `.jbp-msgbar`：进度、错误都完整显示，错误带「重新加载编辑器」按钮（`data-act="jbp-reload"`，重载带时间戳绕缓存）；
  - 加 **8 秒看门狗** `jbpWatchdog()`：还没握手就把「未连接」写进标题旁并给出重载按钮，不再静默；
  - `jbpFill()` 不再因为 `!JBP.ready` 直接退出：先把草稿和选中态落定（面板立刻有反馈），照样把 `postMessage` 排进队列，并分两段报进度「① 正在挑模板… ② 选了 XX 模板，填 N 栏」。
- **涉及**：`app.py`（`/` 缓存头）、`static/print/jb-bridge.js`（`loadFromServer` 异常传播 + ready 兜底）、`static/app.js`（`jbpToast/jbpWatchdog/jbpReloadFrame/jbpFill/renderPrint`）、`static/style.css`（`.jbp-conn/.jbp-msgbar`）
- **提交**：本次

---

### 18. 点流水一个字都不出来 —— 桥把模板导错了参数 + AI 要等 90 秒

- **现象**：进「票据打印」，左边 60 条流水都在，点任意一条，右侧票面**毫无变化**，面板上也没有任何过程提示。
- **原因**（三处叠加，任何一处都足以让它看起来像"功能没做"）：
  1. **导入参数写错**（主因）：`jb-bridge.js` 调 `TPLAgent.exec([{op:'import', templates: clean}])`，但编辑器 `import` 只认 `{json:'字符串'}` 或 `{data:{templates:[...]}}`。传 `templates` 会抛「import: 需要 {json} 字符串或 {templates:[...]} 数据」，**一套服务端模板都进不去**。之后 `jb-fill` 里的 `switch` 找不到那个 id，报「模板不存在」——票面自然一格不动。
  2. **setValues 只认字段名**：`ops.setValues` 内部是 `name2id(t.fields)`，按字段 id 传会被 `remapValues` **整批丢掉且不报错**，还回报"已填 N 栏"。原桥先 `switch` 再从当前模板推 id→名，一旦映射落空就静默失败。
  3. **AI 太慢**：`/api/print/ai/pick` 把 9 套模板的**全部字段**（含 45 栏汇款单）塞进 prompt，实测 **96 秒**才回。前端是"先等 AI 再填"，这 96 秒里界面上只有一行「① 正在…」，人早就以为死了。
- **解决**：
  - 桥的导入改 `{op:'import', json: JSON.stringify(clean)}`，失败再退 `{op:'import', data:{templates:clean}}`；失败必回报，不再静默。
  - `applyFill` 重写：显式校验 `switch` 结果；id→名用**目标模板自己的字段表**换算；一栏都对不上时明确报错（附缺的字段 id），不再谎报"已填"。
  - 桥启动改 `Promise.resolve().then(loadFromServer)`：环境里没 `fetch` 这类**同步异常**也能走到 `catch`，照样发 `jb-ready` + 说明原因，不会「静默死掉」。
  - **规则先填、AI 后补**：点流水先用 `ai:false` 走纯规则（实测 **0.03 秒**）把票面填出来，再在后台发 `ai:true` 复核，**30 秒 AbortController 超时**；返回若模板/值有变就换并记一行，没变就写"AI 认同规则的判断"。这期间可以继续点别的流水（`JBP.fillTok` 令牌防止旧结果覆盖新票）。
  - 服务端 prompt 只发**有 map 语义的字段**（45 栏 → 5 栏），超时 70→30 秒，超时自动回落规则并在 `reason` 里说明。
  - 面板新增**过程记录**（`.jbp-log`）：时间 + 每一步（选中哪笔 / 规则选了哪套填了几栏 / AI 复核结果 / 失败原因），最多留 12 行，不再靠一闪而过的提示。
  - `print_tpl.load_all()` 按**名称去重**（保留记录最多→字段最多→文件最新）：编辑器首次运行给内置模板随机生成 id，换浏览器就会多出一份同名「默认支票」。磁盘不删，只在读取时合并。
- **验证方式**（这轮补上了浏览器侧验证，之前只能靠猜）：
  - 用 `jsdom` 真加载 `editor.html` + 桥，注入 `fetch` 打到本地 8765，模拟父窗口发 `jb-fill` → 断言 `__JB_READ__()` 里字段值落到票面上：**4/4 命中，PASS**。
  - 再用 `jsdom` 加载真实首页 → 调 `renderPrint()` → 用 `source` 伪造 iframe 的 `jb-ready/jb-filled` → 点 `.jbp-item` → 断言面板日志、`JBP.draft`、按钮文案（`更新流水`）都对。
- **涉及**：`static/print/jb-bridge.js`、`static/app.js`（`jbpFill/jbpLog/jbpPaint`）、`static/style.css`（`.jbp-log`）、`print_ai.py`（`_tpl_ccy`、`rule_pick` 合并重复定义、prompt 瘦身）、`print_tpl.py`（`load_all` 去重）
- **提交**：本次

### 18.1 补充：AI 超时按实测调准（30s → 55s）

- 实测这个配置（deepseek-flash，prompt 已瘦到 4.3KB）**一次挑选要 42 秒**。原来定 30 秒，AI 永远超时，
  等于"AI 开关形同虚设"。改成服务端 55 秒、前端 60 秒；**票面在 0.03 秒时就用规则填好了**，
  所以这 55 秒是纯后台复核，不挡人。点下一条流水会 `abort` 上一次未回的请求，不排队堆积。

---

### 19. 收支方向整个反了 + 「写入流水」按钮被挤出屏幕

- **现象**：点流水之后票据确实填出来了，但
  1. 左侧草稿「方向」把**付出去的支票显示成收入**；
  2. 流水列表金额颜色是反的（付电费 245,810 显示绿色，收款 500,000 显示红色），跟「日记账」页的表格对不上；
  3. ① 候选流水占掉 34vh 后，③ 区域的「更新流水／AI 判断／重置」三个按钮被挤到可视区外，能看见的只有标题和账户下拉。
- **原因**：
  1. **方向语义两套并存**。全系统口径是**借方=收入、贷方=支出**（流水表标签就写着「收入（借方）」）。`jbpFill()` 里写成了 `dir = debit>0 ? 'out' : 'in'`——**正好反了**，而 `jbpWrite()` 里又写成 `debit: dir==='out'`，**再反一次**。两次抵消，**写回库的数字碰巧是对的**，所以纯看金额发现不了；但界面上显示的方向、颜色全错。
     更危险的是 **打印→做账**这条路：`/api/print/ai/book` 返回的 `dir` 语义是标准口径（`in`=收到 / `out`=付出），只经过 `jbpWrite()` 一次映射就变成**真错**——AI 判断的「支出」会被写成借方。
  2. 侧栏是 `flex-direction:column` + `overflow:auto`，`.jbp-sec.grow` 没给 `min-height:0`，flex 项按内容撑开不收缩，总高 860px > 容器 836px，底部 24px 直接被裁掉。
- **解决**：
  - `dir` 全局统一成 `in`=收入(借)/`out`=支出(贷)：`jbpFill()` 改 `debit>0?'in':'out'`，列表同改；`jbpWrite()` 改 `debit: dir==='in'`、`credit: dir==='out'`，与批量识别那条路（`app.js` 内 `r.dir==='in'?debit:credit`）完全一致。这样 `.jbp-amt.in` 绿、`.out` 红 也就跟流水表（`e.credit?'red':'green'`）对上了。
  - `.jbp-sec` 加 `flex:none`，`.jbp-sec.grow` 改 `flex:1 1 auto;min-height:150px`，`.jbp-btns` 加 `flex:none;position:sticky;bottom:0`；`.jbp-list` 上限 `34vh → min(26vh,240px)`。改完侧栏 `scrollHeight == clientHeight`（836/836），按钮常驻可见。
- **验证**：新增**真浏览器**页面级回归 `tools/print_ui_e2e.mjs`（本机 Edge headless + puppeteer-core，只读，不写库）：
  ```
  cd tools && npm i && npm run test:ui      # 需 NO_BROWSER=1 python app.py 已在 8765
  ```
  断言四件事：编辑器握手 → 点流水 17ms 出过程记录 → 票面真有值（这次 8 栏：存根/支票两联的日期、收款人、金额大小写） → 草稿方向 `out`（付电费） → 「更新流水」按钮在可视区内。当前 **PASS**。
  另：首页会自动弹「待办提醒」，遮罩挡住所有点击，脚本里先关掉它——这也是人工复测时必须先点的。
- **涉及**：`static/app.js`（`jbpFill` / `jbpLoadList` / `jbpWrite`）、`static/style.css`（`.jbp-sec/.jbp-list/.jbp-btns`）、`tools/print_ui_e2e.mjs`（新增）、`tools/package.json`
- **提交**：本次

---

### 20. 模板以桌面版为准：导入 6 套、清掉系统里那 17 份

- **背景**：桌面版《打印模板.html》把模板和底图整个塞在浏览器 localStorage（`checkPrintTemplate_tpl_<id>`，底图是 dataURL）。
  `file://` 和 `http://127.0.0.1:8765` 是两个 origin，**localStorage 不互通**，所以桌面版里攒的模板在系统里看不到。
- **做法**：
  1. `tools/dump_desk_tpl.mjs`：用 puppeteer 以 `--user-data-dir=.tpl/edgeprof4`（最近一次使用的 profile）打开桌面版 HTML，
     把 `checkPrintTemplate_index_v2` + 每套 `tpl_<id>` 读出来，底图 base64 落地成图片；
  2. `tools/import_desk_tpl.py`：转成服务端格式写 `data/print/templates/<id>.json`，底图进 `data/print/bg/desk_<id>.jpeg`，`bg` 写 `file/<name>`；
     **map 三级兜底**（桌面版已有 → 同名旧模板继承 → 按字段名猜），否则新模板 map 全空，汇款单上四五个「附言」会被同时填同一个摘要；
  3. 旧模板 17 份整体 `move` 到 `data/print/templates_old_<时间戳>/`，**不删**；`data/print` 全量先备份到 `data/backups/print_<时间戳>/`。
- **结果**：列表从 9 套（含 8 份重复的「默认支票」）变成桌面版那 6 套：默认支票 / 请款单(A4横) / 香港支票(HKD) /
  中银汇款单(A4) / 汇款申请书(A4) / 华人本票(211×150)；桌面版里填过的记录（`records`，默认支票 8 条）一并带过来。
- **涉及**：`tools/dump_desk_tpl.mjs`、`tools/import_desk_tpl.py`、`data/print/*`（不入库）

### 21. 写入账必须先确认，并查一遍疑似重复（确认层可改）

- **要求**：任何会进账本的动作都要人点头；AI/识别出来的东西尤其不能点一下就入库；顺带防重复记账。
- **后端**：新增 `POST /api/entries/dup-check`（单笔或 `items` 批量）。规则：
  - 硬前提：金额相等（同票号可例外）；
  - 加分：同账户 +0.25 / 票号同 +0.35 / 同一天 +0.2（≤3 天 +0.1）/ 摘要或收款人很像 +0.2（相近 +0.1）；
  - 减分：方向相反 −0.15；
  - 候选范围：同账户 ±7 天，同公司其它账户 ±3 天（钱可能从别的户走了），票号撞车不限金额。
  - 只看分数 ≥0.45 的，最多回 5 条，带 `why` 文字说明。**只提示不拦**，拦不拦由人决定。
- **前端**：
  - 通用确认层 `jbConfirm()`（Promise，Esc/点遮罩=取消），`z-index` 临时抬到 1300 压住 AI 识别那个 1200 的浮层；
  - `jbpWrite()`：先查重 → 弹确认层，**账户/日期/方向/金额/收款人/摘要/票号 7 个字段都可直接改**，改完点确认写的是改后的值；
    命中重复时额外给「改为更新那条已有的」按钮（把那笔改成更新，不留第二份）；
  - 批量入账 `doSave()`：先整批查重 → 命中的行在表格里标黄底+「疑似重复 N」，确认层里逐笔勾选（取消勾选＝跳过这笔），
    没命中也要再确认一眼（账户/笔数/合计）。
- **验证**（`tools/print_write_e2e.mjs`，只打隔离实例 8766）：
  ```
  JOURNAL_DATA_DIR=<副本> JOURNAL_PORT=8766 NO_BROWSER=1 python app.py
  cd tools && npm run test:write
  ```
  断言：点写入不立即发请求 → 确认层 7 字段可改 → 改金额/摘要后确认 → 库里是**改后**的值且没留旧值 → 同内容再写一次会提示疑似并给「改为更新」。当前 **PASS**。
- **涉及**：`app.py`（`_sim/_score_dup/_dup_hits`、`/api/entries/dup-check`）、`static/app.js`（`jbConfirm/jbcDupList/jbpWrite/doSave`）、`static/style.css`（`.jbc-*`、`.aib-tr.dup`）、`tools/print_write_e2e.mjs`
- **提交**：本次

---

### 22. 仓库里没有数据文件，但有两处「能造出假数据」的地方，加了闸门

- **背景**：用户问「推上去的有没有真实数据 / 有没有虚假数据」。核查结论：`data/` 在远端只有 `.gitkeep`，全历史也只出现过这一个文件；真实库（6 家公司 / 29 账户 / 1860 笔）查「示例/演示/测试/确认层」字样全部 0 命中。**但代码里有两处能造出假数据，都有误伤真库的可能**，一并收紧：
- **① `tools/gen_demo_data.py`**（公开仓库的演示数据生成器，虚构公司「示例贸易/示例科技/示例工程」）
  - 默认行为安全：`journal.db` 已存在就跳过；
  - 但 `--force` 原来是 `os.remove(DB_PATH)` **直接删真库**。改成先 `shutil.move` 到 `data/backups/demo_overwrite_<时间戳>/journal.db` 再重建，并打印备份路径。空文件才直接删。
- **② `tools/print_write_e2e.mjs`**（写入确认层回归，会**真写流水**：金额 987654.32、摘要带「确认层」）
  - 原来是 `JB_BASE` 默认 8766、但**没有任何硬闸门**——谁把 `JB_BASE` 指向 8765 就直接往真账里写测试流水。
  - 加白名单：目标端口不在 `8766/8767/8768/8769` 且没设 `JB_ALLOW_REAL=1` 时，打印提示并 `exit 2`。
- **验证**：
  ```
  JB_BASE=http://127.0.0.1:8765 node tools/print_write_e2e.mjs   # → 拒绝执行，退出码 2
  JOURNAL_DATA_DIR=<临时> python tools/gen_demo_data.py --force   # → 先备份到 backups/demo_overwrite_<ts>/
  ```
  两条都实测通过；真实库里 `确认层/987654/示例/演示` 字样 0 命中，无残留。
- **说明**：`print_seed/templates.json` 是另一回事——5 套**空模板骨架**（字段 8~45 个，预填值 0，记录 `values:{}`），只有版式没有内容，属于正常种子资源；`static/print-assets/*.jpg` 是空白票纸底图，不含公司名与账号。
- **涉及**：`tools/gen_demo_data.py`、`tools/print_write_e2e.mjs`、`docs/ISSUES.md`
- **提交**：本次

---

### 23. 票据打印「删了模板刷新又回来」＋和桌面版模板对不上

- **现象**：①编辑器里删掉一套模板，刷新页面它又回来了；②服务端模板与桌面版《打印模板》不一致，还多出同名副本（两份「默认支票」）。
- **原因**（三条叠加，都不是玄学）：
  1. **删除只删了浏览器**：`editor.html` 的 `deleteTemplate()` 和 `TPLAgent.exec({op:'delete'})` 只 `localStorage.removeItem`，服务端 `data/print/templates/<id>.json` 原地不动。刷新时 `jb-bridge` 的 `loadFromServer()` 全量 `import` 服务端模板 → 被删的又回来。
  2. **桥把本地残留往回灌**：`loadFromServer()` 原来会把「服务端没有、localStorage 有」的模板按名称追加进 `importAll`，这些残留随后被 `dirty→sync` 写回服务端。
  3. **编辑器内置种子被当成用户模板上报**：`initTemplates()` 在 `fetch` 返回前就跑 `seedTemplates()`，给 5 套内置模板生成**随机新 id** 并 `writeTemplate`。桥的 `dirty` 只防抖 700ms，这批脏数据赶在 `import` 之前进了 `pending`，flush 后落到服务端，就成了第二份「默认支票」。`load_all()` 的同名去重只遮住界面，文件越堆越多。
- **解决**：
  - `editor.html`：UI 删除与 `op:'delete'` 两处，删完调 `window.__JB__.deleted(id)`。
  - `jb-bridge.js` 新增 `deleted(id)`：`DELETE /api/print/templates/<id>`，并清掉该 id 的 pending；暴露到 `window.__JB__`。
  - `jb-bridge.js` 新增 `booting` 闸门：首次 `loadFromServer` 完成前 `dirty()` 一律丢弃（种子模板不上报）；`importAll()` 开头清 `pending` + `clearTimeout`。
  - `jb-bridge.js` `loadFromServer()` 不再追加本地独有模板（要迁移本地数据用 `?fromlocal=1` 手动开一次）。
  - `print_tpl.py` `seed_if_empty()` 加 `data/print/.seeded` 标记：灌过一次就不再灌，**把模板全删光再重启也不会自动长回来**（要重播就删掉这个标记文件）。
  - `static/index.html` 版本号 → 2.19.6；iframe `src` 与 `jb-bridge.js` 引用都带 `?v=2.19.6`，避免旧缓存继续跑老桥。
- **数据重置**：`tools/import_desk_tpl.py` 把 9 份服务端模板（含 3 份同名副本）移到 `data/print/templates_old_<ts>/`，从 `tools/_desk_tpl/` 重灌桌面版 6 套（id 与桌面版一致）；整目录备份在 `data/backups/print_<ts>/`。当前 6 套：默认支票(8 字段/8 记录)、请款单(A4横)、香港支票(HKD)、中银汇款单(A4,45 字段)、汇款申请书(A4)、华人本票(211×150)。
- **验证**（隔离实例 8766 + Edge headless，跑完删脚本）：
  ```
  JOURNAL_DATA_DIR=<副本> JOURNAL_PORT=8766 NO_BROWSER=1 python app.py
  node <回归脚本>.mjs
  ```
  断言全 PASS：打开页面不新增服务端文件 → `exec delete` 服务端 −1 → UI 点「✕」服务端 −1 → 刷新后被删的两套都不回来 → 编辑器套数 = 服务端套数 → 无 console 报错。
  另有 `print_tpl` 函数级测试：空目录首启灌 5 套并写 `.seeded`；清空全部模板再重启 = **0 套**（不再重灌）。
- **涉及**：`static/print/editor.html`、`static/print/jb-bridge.js`、`print_tpl.py`、`static/app.js`、`static/index.html`、`tools/import_desk_tpl.py`
- **提交**：本次

---

### 24. 导入的模板跟桌面版对不上：导出脚本读错了浏览器 profile

- **现象**：按上面第 23 条把「桌面版模板」导进日记账后，用户截图说「不对啊」。日记账里是 **默认支票 / 请款单(A4横) / 香港支票(HKD) / 中银汇款单(A4) / 汇款申请书(A4) / 华人本票(211×150)**；用户屏幕上的桌面版是 **澳门支票 / 广发提款单 / 香港支票(HKD) / 汇款申请书(A4) / 华人本票(211×150) / 中银汇款单**。名字、记录条数、字段数全不一样。
- **原因**：`tools/dump_desk_tpl.mjs` 把 `--user-data-dir` 写死成 `C:/Users/Lenovo/Desktop/打印模板/.tpl/edgeprof4` —— 那是早期调试用的**空 profile**。用户平时是直接双击 `打印模板.html`，模板存在**默认 Edge profile** 里。所以导出来的是 15:12 那次遗留的旧快照，不是用户当下的数据。
  - 间接原因：`file://` 的 localStorage 按 profile 隔离，两个 profile 同名文件互不可见，光看模板名字又都像（底图都是澳门华人银行），很容易误判为「导成功了」。
- **解决**：
  - `dump_desk_tpl.mjs` 重写：先把主 profile 的 `Local State` + `Default/{Local Storage, Preferences, Session Storage}` 拷到 `%TEMP%/edgeprof_dump`（主 profile 被运行中的 Edge 锁着，不能直接用），再用副本 `launch`；支持 `--out` / `--profile`；多页模板 `extraPages[].bg` 一并抽成文件（不然 `normalize()` 会因为 `bg` 为空把整页丢掉）。
  - `import_desk_tpl.py` 支持 `--src`（默认仍 `tools/_desk_tpl`），并处理 `extraPages[]._bgFile` → `data/print/bg/desk_<id>_p<n>.jpeg`。
  - `.gitignore` 加 `tools/_desk_tpl*/`：导出中间产物含真实收款人、金额，绝不入库。
- **验证**：导出 6 套 → `澳门支票(8 字段/12 记录)`、`广发提款单(5/1)`、`香港支票HKD(8/15)`、`汇款申请书A4(21/3，附加页 1)`、`华人本票(6/2)`、`中银汇款单(18/6)`，与桌面版逐个对上；导入后 `/api/print/templates` 返回同样 6 个 id 与名称；Edge 逐套切换渲染，无 console 报错，底图与字段位置正常。
- **重新导出的正确姿势**：
  ```
  node tools/dump_desk_tpl.mjs --out tools/_desk_tpl2
  python tools/import_desk_tpl.py --src tools/_desk_tpl2
  ```
- **涉及**：`tools/dump_desk_tpl.mjs`、`tools/import_desk_tpl.py`、`.gitignore`、`data/print/templates/*`（数据，不入库）
- **提交**：本次

### 25. 票据打印左侧账号选择不区分公司，全部公司下账户混成一坨

**现象**
- 「全部公司」视图下，① 的账户下拉是一长串平铺，中山、横琴、澳门各家的户名混在一起，分不清哪个户属于哪家公司
- 同一界面里 ③「存成一笔新流水」的账户下拉也是全平铺
- 选定单个公司后，① 的下拉**仍然列出别家公司的账户**（越权错觉，选中后必然筛出 0 条）
- 流水列表本身也看不出某笔属于哪家公司，只能靠账户名猜

**原因**
- `renderPrint()` 里下拉直接 `S.accounts.map(...)`，没做公司过滤也没分组
- 列表 `jbpLoadList()` 拿到后端给的平铺数组就往模板里塞，未按 `account.company_id` 归堆
- 切换公司时只重建视图，`JBP.accId` 若指向上一家公司的账户会被继续带进查询

**解决**
- 新增 `accOptionsByCo(list, curId, withAll)`：单一公司时平铺，全部公司时按 `optgroup` 分公司分组（label 带账户数），排序用 `coOrder()` 跟侧栏公司下拉完全一致
- ① 用 `jbpAccOptions()`（带「全部账户」空项），③ 用 `accOptionsByCo(list, d.account_id, false)`（不带空项），两处共用同一套分组
- `jbpGroupByCo(items)`：按 `account.company_id` 把流水归堆，段间顺序同侧栏公司顺序（不按"谁最新谁在前"，避免每天顺序乱跳）；只有 ≥2 家时才插标题，单公司不插噪音
- 分组标题 `.jbp-grp` 吸顶（`position:sticky`），滚长列表时知道当前是哪家的账
- `renderPrint()` 开头清理越界筛选：`JBP.accId` 不属于当前公司就重置为空
- 顺手修：306px 侧栏里搜索框和账户下拉挤一行，搜索框只剩 170px、账户名显示不全 → `.jbp-search` 改竖排两行、各占 100% 宽
- 取数上限 60 → 120，避免小公司最近无流水时在「全部公司」里整段消失

**涉及**：`static/app.js`（`accOptionsByCo`/`coOrder`/`jbpAccOptions`/`jbpGroupByCo`/`renderPrint`/`jbpLoadList`/`jbpDraftForm`）、`static/style.css`（`.jbp-grp`、`.jbp-search`）、`static/index.html`（版本 2.19.8）
**验证**：Edge headless 实测——全部公司 6 家公司 optgroup 顺序与侧栏一致、列表 5 段（60/8/2/14/36 笔）；单公司平铺且不含别家账户；选账户后筛到单户；切到另一家公司时筛选自动清空、草稿账户跟着换；`account_id` 过滤后端确认只返回单户
**提交**：本次

### 26. 新增流水不能选支付方式/打印模板；汇款单那一堆栏位每次都要重填；AI 上传没有发送键

**现象**
- 记一笔汇款时，票面要填的收款银行地址、SWIFT、国家、收款账号、付款账号等十来个栏位，流水里根本没有，只能到打印页一个个手填；同一家公司每次都要重填一遍
- 记账时不知道这笔是支票还是汇款，打印页只能靠规则/AI 猜模板
- AI 上传区选了文件（或粘贴截图）就立刻调模型，备注还没写就发出去了，没有「发送」这一步

**原因**
- `entries` 表没有支付方式/模板字段，`/api/print/ai/pick` 只能按规则猜模板
- 模板里 `map` 为空或 `-` 的栏位（地址/SWIFT/国家/账号…）没有任何地方存，每次都从零填
- `aiParseEntry()` 在 `picker.change` / `drop` / `paste` 三个入口里直接 `runFiles()`，备注框形同虚设

**解决**
- **流水加两列**（`_migrate`，不展示在列表/编辑页之外）：`pay_method`（`''`/`check`/`remit`，非法值一律清空）、`print_tpl`（模板 id）。`add_entry` / `upd_entry` 都写入
- **公司级打印资料**：新增 `data/print/pay_profiles.json`，键 `公司id|模板id`，值是 `{字段id: 值}`
  - `GET/PUT /api/print/pay-profile`（PUT 合并写入，传空字典=整份清掉；原子替换写文件）
  - `GET /api/print/tpl-fields/<tid>`：回这套模板「必须手填」的栏位（`map` 空或 `-` 且非 auto）
- **新增流水弹窗**：加「支付方式」+「打印模板」两个下拉。选支付方式会按模板名关键词（支票/本票/提款、汇款/匯款/电汇）预选一个模板，人可改；
  选了模板就把「必须手填」的栏位渲染成表单，按公司自动带出上次填的，**改完 900ms 防抖自动存**，关弹窗时再兜一次底
- **打印页联动**：`jbpFill()` 的模板优先级改为「人指定 > 流水带的 print_tpl > AI 挑」；规则填完后追加 `fillProfile()`，把公司存的那份资料补进票面（AI 复核换模板后会再补一次）
- **AI 发送键**：选文件/拖拽/粘贴只进待发送队列（列表可逐个移除、可清空），点「发送给 AI 识别」才调模型，备注跟着一起发

**涉及**：`app.py`（`_migrate`/`_pay_method`/`add_entry`/`upd_entry`）、`print_tpl.py`（`pay-profile`、`tpl-fields`）、`static/app.js`（`payBlock`、`jbpFill`、`aiParseEntry`、`closeModal`）、`static/style.css`、`static/index.html`（版本 2.20.0）
**验证**：隔离实例 8766 + Edge headless——选「汇款」自动挑「华人银行汇款单」并出 15 个手填栏；填 2 栏后提示「已自动保存」；重开弹窗带出这 2 栏；另一家公司为空；
选文件后按钮变「发送给 AI 识别（1 个文件）」且未开始识别；`pay_method` 传非法值被清空；打印页点带 `print_tpl` 的流水自动切到「中银汇款单」，规则填 6 栏 + 补公司资料 3 栏，无 console 报错
**提交**：本次

### 27. 汇款单要填的栏位太多；汇款人/收款人没有档案，每笔重敲；票面同名栏只填得上一处

**现象**
- 新增流水选「汇款」后，弹窗一次甩出 15 个手填栏（参考号、电滙勾选、71A OUR、服务费、收款人地址…），大半用不上
- 汇款人地址、收款人地址、收款账号、收款银行、银行地址、SWIFT 这些每笔都要重敲一遍，同一家公司反复填
- 华人银行汇款单的「请扣除账户」「手续费扣款账户」在票面有两处（客户联 + 银行联），打印时只填得上第一处
- 华人单「匯款人地址①」其实落在「按賬戶留存地址」勾选框上（值一直是 ✔），却被当成地址栏
- 中银汇款单「收款人地区」的 map 配成了 `party`，会把收款人名字印进地区栏

**原因**
- `tpl-fields` 只按「map 为空或 '-'」机械列出全部非联动栏位，没有白名单
- 票面这些栏位在库里没有任何地方存，只能每次手填；公司级 `pay_profiles.json` 又会把上一次填的收款人资料带到下一笔，串数据
- 编辑器 `setValues` 内部走 `name2id(字段名→id)`，同名字段只能命中第一个；按 id 传会被 `remapValues` 静默丢弃
- 栏位坐标是早期手工摆的，没对过底图线位

**解决**
- **白名单**：`print_tpl.DEFAULT_PAY_FIELDS`（可被 `data/print/pay_fields.json` 覆盖）按模板 id 指定要出的栏位 + 显示名；配了白名单的模板只出这些（带 map 的也出），没配的退回老口径。华人单 15 → 13 栏、中银单 12 → 14 栏（但全是收款方/汇款方资料，不再有勾选框和参考号）
- **汇款人 / 收款人档案库**（新模块 `payee.py`）
  - 表 `payees(kind=remitter|beneficiary, company_id, name, address1/2, account, tel, bank, bank_address1/2, swift, city, country, bank_country, note)`
  - 路由 `GET/POST /api/payees`、`PUT/DELETE /api/payees/<id>`；POST 同 `kind+company_id+name` 已存在就整份覆盖
  - `payee.slot_of(field)` 按字段名关键词判这栏归哪一方的哪个槽位（`PROFILE_ONLY` 先排除手续费/服务费这类）
  - `GET /api/print/payee-fill?tpl_id=&remitter_id=&beneficiary_id=` 把档案翻成 `{字段id: 值}`，弹窗和打印页共用同一套
  - `get_payee(pid, kind)` 强制校验 kind —— 两方 id 是同一张表混着发的，不校验会把汇款人当收款人用（已踩过）
- **流水挂档案**：`entries` 加 `remitter_id` / `beneficiary_id`（`_migrate`），`add_entry`/`upd_entry` 都写。
  打印时优先级：规则 → 公司资料 → **档案**（档案是「这一笔」的，压过公司级最后一次填的）
- **弹窗**：汇款人 / 收款人两个 `datalist` 输入框 + 「存入档案」按钮；选中档案整组带出，收款人名字同步到「对方单位」；
  表单按「汇款方（存档案）/ 收款方（存档案）/ 其它（按公司记住）」分三组；**提交记账时自动建档或更新档案**
  （`window.__entPaySync`），不落档案的话这些栏位一关弹窗就丢
- **同名栏都填**：编辑器新增 `setValuesById` op（按字段 id 逐个赋值），桥 `applyFill` 先按名字 `setValues` 再按 id 补一遍
- **票面栏位整理**（`tools/fix_remit_addr_fields.py`，坐标用 PIL 扫底图暗线量出来的，不是肉眼估）：
  华人单地址框 157.87~169.08mm，补「匯款人地址1 / 匯款人地址2」两行；原「匯款人地址①」改名
  「按賬戶留存地址（勾選）」并留在勾选框上（方块实测 x 27.14~30.39 / y 153.55~156.66，原位是对的）；
  中银单「匯款人地址」格被「按賬戶留存地址」提示占满，没空白可写，不加栏位；中银单「收款人地区」map 改 `-`
- **自动建档**（`tools/seed_payees.py`）：从模板记录里已填的票面资料 + 本票「抬頭人」建了 6 个汇款人、6 个收款人；
  流水里的 `party` 混着「员工报销/工资/个人名」，默认不灌（`--with-parties` 才灌）

**涉及**：`payee.py`（新）、`app.py`、`print_tpl.py`、`static/app.js`、`static/style.css`、`static/index.html`、
`static/print/editor.html`、`static/print/jb-bridge.js`、`tools/seed_payees.py`、`tools/fix_remit_addr_fields.py`（版本 2.22.0）
**验证**：隔离实例 8766 + Edge headless——选「汇款」自动挑「华人银行汇款单」出 13 栏分三组；选汇款人/收款人档案后
11 栏自动带出、对方单位同步、隐藏 id 正确；手填新收款人直接提交 → 自动建档且流水带上 `beneficiary_id`；
打印页点该流水：规则 6 栏 + 公司资料 2 栏 + 档案 11 栏，两处「请扣除账户」都填上；渲染截图确认 ✔ 落在勾选框内、
地址两行落在地址框内不重叠；错配 id（把汇款人 id 当收款人）返回空；正式服务 8765 只读复核通过
**提交**：本次

---

## 2026-12-04 上传流水：按钮文案定死 + AI 识别只留一层审核

**现象**
- 票据打印页左下角那个按钮，会随状态在「写入流水 / 更新流水」之间换，点过「AI 判断」重算后又换一次，人站在那儿不知道该点哪个。
- 新增流水里 AI 认出流水后，要过「汇总确认 → 查重确认 → 入账确认」三层窗；支付方式（支票/汇款）还只能回左侧表单里选。

**原因**
- 按钮文案被 `jbpPaint()` 每次重绘时按 `JBP.src` 重新赋值，写在两处（初始渲染 + 重绘）。
- `openBatch()` 的 `doSave()` 串了两个 `jbConfirm`；且 `POST /api/entries/batch` 的 INSERT 不带 `pay_method` / `print_tpl`，支付方式选了也存不进去。

**解决**
- **按钮恒定「上传流水」**：初始渲染与 `jbpPaint()` 都写死；「会不会覆盖已有流水」只放在 title 和「③ 上传流水 · 会覆盖 #id」小字里；确认层 okText 同样统一成「上传流水」，字段硬差异只把按钮变红、不换词；完成提示改「已上传流水 #id」。
- **AI 识别只留一层**（`openBatch` 重写）：打开就后台查重，命中只在行上标黄、不拦人；顶部选支付方式（支票/汇款，按账户记 localStorage）并自动配名字对得上的打印模板；点「上传流水」直接写库，去掉两层 `jbConfirm`。
- 重新识别改为整批替换（`rows = got`），不在旧结果上叠加；打开前先移除已有弹层。
- `POST /api/entries/batch` 支持 `pay_method` / `print_tpl`（整批一个默认值，行内给了以行内为准）。
- 汇款人 / 收款人改成**只读带出**：删掉「存入档案」按钮和提交前自动建档/覆盖（`saveArch`、`__entPaySync` 的建档段）。选了名字带出地址账号，改过只对当前这笔有效，不回写档案；「按公司记住」的手续费账号仍静默保存，不再冒提示。

**涉及**：`app.py`、`static/app.js`、`static/style.css`、`static/index.html`（2.23.0）
**验证**：隔离 8766——`batch` 带 `pay_method=remit` 落库核对通过（`entries.pay_method=remit`）；Edge headless 打开 `#print`，按钮为「上传流水」，从列表选一条流水带入后仍是「上传流水」，无 console 报错。
**提交**：本次

---

## 2026-12-07 打印页拆成两页签 + 顺序改成「先流水后模板」+ 自动选模板说清理由

**现象**
- 票据打印页左侧把「打印票据」和「上传流水」挤在同一栏里，看着别扭。
- 顺序是「① 选模板 · 选流水」——模板下拉在最上面，实际操作却是先有流水才知道用哪套模板。
- 系统其实会按币种/票种/票号自动挑模板，但界面上不说明为什么挑中这套，也没法让 AI 重挑。

**原因**
- `renderPrint()` 把列表、模板、当前票据、过程记录、上传草稿全塞进一个 `aside`。
- 模板优先级写死在 `jbpFill()`：`JBP.tplId`（人指定）> `e.print_tpl`（记账时选的）> AI 挑；`#jbpTpl` 的 change 只 `jbpPaint()`，换了模板不重填票面。
- 后端 `rule_pick()` 只返回模板，不返回「为什么是它」。

**解决**
- **页签拆分**：左侧顶部「🖨 打印票据 / 📥 上传流水」两个页签（`JBP.tab`，记 localStorage）。
  打印页签 = ① 选要打印的流水 → ② 选模板 → ③ 当前票据；上传页签 = 草稿表单 + 上传流水/AI 判断/重置。
  过程记录两页共用，常驻底部。右侧票面 iframe 不重建，切页签不丢票面内容。
- **顺序调换**：流水列表在上、模板下拉在下。`#jbpTpl` change 时若已选中流水（`JBP.src`）→ 重新 `jbpFill()` 按新模板重填一张新票。
- **自动选模板说清理由**：后端新增 `rule_pick_why()`，`/api/print/ai/pick` 在 `by='rule'` 时返回人话理由
  （如「币种 MOP 对得上；流水里有票号」），前端显示在「② 选模板」下方：`当前：澳门支票　规则：币种 MOP 对得上`。
- **让 AI 重新挑**：`jbpFill(id, {forceAI:true})` —— 人指定的、流水自带的模板都不算，AI 自由挑模板并重填；
  规则仍先填（秒回），AI 回来再换。
- 侧栏纵向变挤导致的重叠：`.jbp-pane` 内部可滚、列表区 `overflow:hidden`、列表提示收进 title、过程记录压到 60px。

**涉及**：`print_ai.py`、`static/app.js`、`static/style.css`、`static/index.html`（2.24.0）
**验证**：Edge headless 打 8765——点流水自动挑「澳门支票」并显示「规则：币种 MOP 对得上」；
下拉改「华人银行汇款单」后票面重填 6 栏；点「让 AI 重新挑」走 forceAI 分支无报错；
两个页签切换正常，各区块实测无重叠（pane 610 + 过程记录 101 = 侧栏 828）；控制台无报错。
**提交**：本次

---

## 2026-12-07 自动挑的模板被当成「人指定」，后面所有流水都被锁死

**现象**
- 先点一条 HKD 流水（自动挑了香港支票），再点一条 MOP 支出，票面仍然生成在香港支票(HKD)上，
  金额还印成 `HKD 3,200.00` —— 实际那笔是 MOP 3,200。

**原因**
- `jbpFill()` 里锁定优先级写成 `JBP.tplId || e.print_tpl || ''`，而 `JBP.tplId` 有三个写入方：
  ① 人在下拉里选（真·人指定）；② 自动挑完 `apply()` 写回；③ 流水自带 `print_tpl` 写回。
  后两个都是「系统猜的」，却被 ① 同一个字段承载，于是**第一笔流水的自动结果把后面所有流水都锁死**。
- 右侧编辑器里切模板不同步 `JBP.tplId`，所以「在右边选过 HKD」本身不锁定，
  真正锁定的是上一笔自动挑的结果 —— 两者叠加看起来就像右边选的模板阴魂不散。

**解决**
- 拆成两个状态：`JBP.tplPin`（只有人在「② 选模板」下拉里选了才算，存 localStorage `jbPrintTplPin`）
  与 `JBP.tplId`（当前票面正在用哪套，自动挑的也写，只用于显示）。`tplPin` 优先级：
  人指定的 > 流水记账时选的 > 按每笔流水各自自动挑。
- `jbpLoadTpls()` 校验 `tplPin` 是否还存在（模板被删就清掉）。
- 「② 选模板」下方标明这套是**你指定的**还是**自动挑的**；下拉首项文案改「（每笔流水各自自动挑）」。
- 新增 `jbpTplCcy()`（与 `print_ai._CCY_WORDS` 同一套关键词）：人指定的模板币种与这笔流水账户币种不符时，
  过程记录标红 + 浮动提示，不静默印错币种。

**涉及**：`static/app.js`（2.24.0）
**验证**：Edge headless 8765——点 MOP 流水→澳门支票；点 HKD 流水→香港支票(HKD)；再点 MOP→回到澳门支票
（三次都是「自动挑的」，`tplPin` 始终为空）；下拉指定香港支票后点 MOP 流水→保持香港支票并提示
「模板「香港支票(HKD)」是 HKD，这笔流水的账户是 MOP，票面币种会对不上」；下拉改回自动后 `tplPin` 清空。
**提交**：本次

---

## 2026-12-07 「来自流水 #undefined，保存会把这一笔改掉」这条黄条误导人

**现象**
- 上传流水页签的草稿表单下方冒出黄条：`来自流水 #undefined，保存会把这一笔改掉（不会新增）`。
  一笔还没入账的新票也这么说，看着像要改掉某笔已有账。

**原因**
- 黄条由 `jbpDraftForm(d, linked)` 的第二个参数控制，`jbpPaintDraft()` 里传的是 `!!JBP.draft`。
  但 `JBP.draft` 会在输入/下拉事件里被懒创建成 `{}`（`if(!JBP.draft) JBP.draft = {}`），
  所以「人手动改了几个字段」也被判成 linked，`d.entry_id` 自然是 `undefined`。
- 而且这条话术本身就是三处重复：确认层已经写「上传流水 · 会覆盖 #id」+ 覆盖对照表，
  ③ 标题也带「会覆盖 #id」，侧栏这一条纯属多余。

**解决**
- 直接删掉这条黄条与 `linked` 参数（`jbpDraftForm(d)`），
  「会不会覆盖已有流水」只在两处说：③ 标题后缀、确认层标题与覆盖对照表。
- 清掉已无引用的 `.jbp-link` 样式。

**涉及**：`static/app.js`、`static/style.css`、`static/index.html`（2.24.1）
**验证**：Edge headless 8765——选流水带入后切「上传流水」页签，`.jbp-link` 不存在、草稿区无 `undefined`；
点草稿摘要输入后再查仍无；控制台无报错。
**提交**：本次

---

## 2026-12-07 上传流水页签：去掉「会覆盖 #id」字样、补三栏、票号不再被 AI 抹掉

**现象**
1. 上传流水页签标题写 `上传流水 · 会覆盖 #2947`，人看着以为动的是别的账。
2. 新增流水里有「支付方式 / 备注 / 未兑现」，打印页的上传草稿里没有，只有 8 栏。
3. 在草稿票号里手填 `00295009`，点一下「AI 判断」就被清空。

**原因**
1. 标题由 `JBP.src` 拼字符串；确认层标题同样拼了 id。这条信息在确认层的覆盖对照表里已经说清，重复且刺眼。
2. `jbpDraftForm()` 只有账户/日期/方向/金额/收款人/摘要/票号/项目，`jbpWrite()` 里 `note:''`、`pending:0` 还是写死的。
3. `jbpBook()` 用 `Object.assign` 整块替换 `check_no: r.check_no`，而澳门支票/香港支票模板**没有票号栏**
   （号码是底图自带的图案），后端 `rule_book()` 的 `check_no` 必然为空 → 手填值被空值覆盖。

**解决**
1. 面板标题与确认层标题都只写「上传流水」；「会不会覆盖已有」只在真正有差异时的覆盖对照表里出现。
2. 草稿补齐三栏：**支付方式**（支票/汇款/不指定）、**未兑现/未到账**（勾选框）、**备注**（多行）。
   `jbpReadDraft()` 支持 checkbox，`jbpWrite()` 带上 `pay_method` / `note` / `pending`（后端早已支持）。
3. `jbpBook()` 改为只覆盖识别出内容的字段：`check_no: r.check_no || prev.check_no || ''`，
   项目同理；备注/支付方式/未兑现一律保留。票号**不做自动识别**（底图自带号码，人可手填）。
4. 票号栏标签加「手填」提示。

**涉及**：`static/app.js`、`static/index.html`（2.24.2）
**验证**：Edge headless 8765——标题只剩「上传流水」，页面无「会覆盖 #」；手填票号 00295009 + 备注 + 支付方式=支票 + 勾未兑现，
点「AI 判断」后票号/备注/支付方式原样保留，未兑现仍勾选；勾选框单击一次切换一次（无双触发）；控制台无报错。
**提交**：本次

---

## 2026-12-07 Agent 不再占侧边：导航去掉入口、默认收起、三档宽度、页内「问 AI」

**现象**
- 左侧导航里有一项「🤖 Agent」，和右下悬浮球、Alt+A 是同一个动作，三处入口。
- 刷新页面后如果上次是开着的，会自动弹出来把主区挤掉半屏（表格横向滚动、卡片降列）。

**原因**
- 入口重复：`#navAgent` 与 `#agentFab` 都触发 `agent-toggle`。
- `initAgentDock()` 读 `localStorage.journal_agent_open === '1'` 就自动 `agentOpen()`。

**解决**
- **导航去掉 Agent 项**（`#navAgent` 删除，JS 里的 `?.` 引用无害保留）。入口只剩 Alt+A、右下悬浮球、页内「问 AI」。
- **默认收起**：不再记忆上次开关状态，进页面一律收起；`#agent` 深链接仍然直接打开。
- **三档宽度**：面板头部加「窄 380 / 宽 560 / 整屏」。整屏时抽屉盖满窗口、主区不挤压（`body.agent-full`），
  档位存 `journal_agent_size`；手动拖动左边缘后回到 `custom`，用拖出来的宽度。
- **页内「问 AI」**（`agentAsk(ctx)`）：日记账每行操作列、票据打印页每条候选流水旁加 🤖 小按钮，
  点开抽屉并把当前这笔写成一句话放进输入框（**不自动发送**），人按发送才算数。
  打印页的按钮走 `jbp-ask` 分支，只开抽屉、不触发 `jbp-fill`，不会顺手改票面。
- 顺带：打印页候选流水的悬停提示去掉「填完点保存会改掉这一笔（不新增）」字样。

**涉及**：`static/index.html`、`static/app.js`、`static/style.css`（2.25.0）
**验证**：Edge headless 8765——导航无 Agent 项；进页面抽屉关闭；日记账 9 行各有 🤖，
点第一行后抽屉打开、输入框预填「看看流水 #2873：2026-12-02 付梁城…支出 2,500.00」；
窄→`--agent-w 400`、宽→560、整屏→抽屉 1500px 且主区 `margin-right:0`；Esc 收起；
刷新后不自动弹出；打印页 120 条候选各有 🤖，点击后只开抽屉不填票面；控制台无报错。
**提交**：本次

---

## 2026-12-07 拖动要再点一下才结束 + 打开 Agent 后表格被截断

**现象**
1. 拖 Agent 面板左边缘调宽，鼠标松开后还在跟着走，得再点一次左键才停。
2. 打开 Agent 后主区变窄，日记账表格右侧的余额/标签/凭证/状态/操作列被切在面板边上，
   看起来像被面板「挡住」，也没有明显可横向滚动的迹象。

**原因**
1. 拖动用的是 `mousedown` + 监听 `window` 的 `mousemove/mouseup`。票据打印页右边是 iframe（票面预览），
   拖到左边缘会移进 iframe 上方，**iframe 把 mouseup 吞了**，父窗口收不到 → `dragging` 一直是 true、
   `body.agent-resizing` 也没摘掉，表现就是「松手还在拖」。
2. 日记账表格自然宽度 1001px（11 列），1366 屏开 Agent 后容器只剩 716px，`.tbl{min-width:640px}` 只是下限，
   实际靠 `.tbl-wrap` 横向滚动；滚动条在表格底部、颜色又浅，人根本看不出还有列。

**解决**
1. 拖动改 **pointer 事件 + `grip.setPointerCapture(pointerId)`**：指针被捕获到 grip，跨 iframe、出窗口都还能收到
   `pointerup`/`pointercancel`；再加 `window pointerup`、`window blur`、`visibilitychange` 三处兜底收尾。
   同时 `body.agent-resizing iframe{pointer-events:none}`，拖动期间 iframe 不再抢事件。
2. **主区变窄时自适应收列**，而不是让人横向拖：
   - 三个次要列（标签 / 凭证 / 状态）加 `jr-opt`，打开 Agent 即 `display:none`；
   - 视口 <1440 时连「单据号」也收起（`jr-no`）；
   - 单元格内边距 6px、摘要列 165px，1366 屏实测表格 716px = 容器 716px，**不用横向滚**；
   - 操作列（🤖/删除）`position:sticky;right:0`，万一还要滚也不会被滚走；
   - `.tbl-wrap` 滚动条改为常显细条（`scrollbar-width:thin` + 自定义 thumb）。
   关掉 Agent 后各列自动恢复（实测 11 列 → 开 7 列 → 关回 11 列）。

**涉及**：`static/app.js`、`static/style.css`、`static/index.html`（2.25.1）
**验证**：Edge headless——拖到 iframe 上方松手，`--agent-w` 停在 460px、`body.agent-resizing` 已摘除，
之后移动鼠标宽度不再变；1366 屏开 Agent：表格 716/716 无横向滚动、余额完整显示「511,047.37」、
🤖 与删除可见；1536 屏表格 886/886；控制台无报错。
**提交**：本次

---

## 2026-12-07 回滚「表格按容器宽重排」：强行定宽反而更难读

**现象**：2.25.2 打开 Agent 抽屉后，日记账表格被 `table-layout:fixed` + 逐列内联宽强行压实，
摘要列只剩 110px、操作按钮缩到 11px，整表挤成一团；用户反馈「问题更大了」，要求先改回去。

**原因**：`jrFitTable()` 的思路是错的——它假设「列宽可以随便指定、只要塞进容器就行」。
实际上日记账 6 列（日期/摘要/收入/支出/余额/操作）在 850px 里**本来就放得下**（自然布局会自动分配），
强行定宽只是把摘要的余量抢走；容器再窄（<700px）时定宽也不能让内容变少，只是把文字挤成两行。
真正该做的是**减列**（已在 2.25.1 用 `jr-opt` / `jr-no` 做）+ **必要时横向滚动**，不是压列宽。

**解决**：`git revert 58c16c2`，删掉 `jrFitTable()`、内联列宽、`table-layout:fixed` 那一套，
回到 2.25.1 的「打开抽屉收次要列 + 自然布局」；版本号升 2.25.3 破缓存。

**保留**：2.25.1 的布局不变——1500 屏实测 日期/单据号/摘要/收入/支出/实际余额/操作 全可见，
金额完整（511,047.37），摘要正常折行，无横向滚动。

**涉及**：`static/app.js`、`static/style.css`、`static/index.html`（2.25.3）
**验证**：Edge headless 1500/1366——开抽屉后表格 850/850、716/716 均无横向滚动，金额完整；
1280 屏仍会是表格 711 > 容器 630（6 列放不下），sticky 操作列会压住余额列右边缘，属既有问题，另议。
**提交**：本次

---

## 2026-12-07 打开 Agent 后「标签、备注」整列消失

**现象**：点开 Agent 抽屉，日记账表格里的「标签（含📝备注）/凭证/状态」三列不见了，用户以为数据丢了。

**原因**：为了不横向滚动，2.25.1 加了 `body.agent-open #jrTable .jr-opt{display:none}`，
把这三列整列隐藏；`<1400` 还连「单据号」一起隐藏。备注本来就渲染在「标签」单元格里（`📝` 那行），
所以标签被隐掉，备注跟着一起消失。**数据没丢，是显示层被按住了。**

**解决**：一列都不收，改为「能滚就滚，并且明确告诉人」：
1. 删掉 `jr-opt` / `jr-no` 的 `display:none` 规则，11 列全在（实测 1257 宽开抽屉：`hidden:[]`）；
2. 删掉操作列 sticky——它在溢出时会压住余额列（只露半个数字），比滚动更糟；
3. `jrScrollHint()`：溢出时给 `.tbl-wrap` 加 `overflow-r`（右边缘内阴影）+ 表格上方显示一行提示
   「↔ 窗口放不下全部列，表格可以左右拖动：标签/备注在最右边…」，滚到最右自动消失；
4. `jrFitWrap()`：把表格 `max-height` 往下夹到窗口内，横向滚动条别跑到屏幕外。
   现代 Edge 是悬浮滚动条、不动不显示，所以必须有第 3 条那行文字提示。

**为何不能靠 CSS 收窄**：用户窗口 1257×669，抽屉 380 → 主区 641、表格容器 607；
11 列自然宽 931，怎么压都塞不进（压列宽＝2.25.2 的错，已回滚）。

**涉及**：`static/app.js`、`static/style.css`、`static/index.html`（2.25.6）
**验证**：Edge headless 1257×669 / 1257×940——开抽屉后表头 11 列全在、`hidden:[]`；
容器 607 内容 931 → 提示行出现；`scrollLeft=324` 到最右后提示与内阴影消失；控制台无报错。
**提交**：本次

---

## 2026-12-07 Excel 导出改版：一账户一页 → 一公司一页横向多账户并排

**现象**：全量导出的账页是「每个账户一页、纵向 9 列（日期/单据号/摘要/对方单位/收入/支出/余额/标签/状态）」，
与会计实际在用的《2026年银行日记账（带目录）》手工表格式完全不同，导出的表没法直接交付。

**原因**：原 `write_account_block` 按账户拆页，列结构是界面流水的镜像，不是账簿口径。

**解决**：新增 `write_multi_account_block`，一页横向铺开同一公司的全部账户：
1. 列骨架 `月 | 日 | 摘要 + n×(借方|贷方|余额) [+ 备注]`，账户表头写「账号：xxx（币种·银行）」，无账号的账户写账户名；
2. 四行表头：年度 / 摘要+账号 / 月·日 / 借贷余，合并关系照参考表（摘要跨 4 行、月日跨 3 行、账号跨 2 行、借贷余跨 2 行）；
3. 第一条数据行＝「期初余额」，余额列逐行累计 `=上一行+本行借-本行贷`；某账户当日无发生额时＝上一行余额；
4. 按日期聚合流水，同日多账户分行；跨年插「2026 年」分隔行，年度格写 `2025-2026`，余额公式自动跳过该行；
5. 未兑现/未到账仍不导出；有票号/标签/备注时自动补「备注」列（参考表没有，但信息不能丢）；
6. 筛选用 adj 补偿，余额仍等于真实累计（含被筛掉的流水）；
7. 末尾「本期合计」行（借方 SUM / 贷方 SUM / 期末余额）——参考表没有，账务必需，不要可删；
8. 设了单独期间的账户各自独立成页，其余并排；目录跳转按账户落到对应页的对应列；
9. 样式做干净版：深蓝表头、细边框 `#C9D3E0`、期初行浅黄、金额 `#,##0.00_);[Red](#,##0.00)`、
   冻结 `D7`、打印重复表头 `3:6`、横向 A3 适应一页宽。

**坑**：
- `ws.merge_cells()` 只吃关键字参数，传位置参数会被当成 `range_string`，报
  `TypeError: argument of type 'int' is not iterable`；
- 合并会重建单元格，样式必须放到合并**之后**刷，否则填充/边框丢失（MergedCell 的 fill 读回是 00000000 属正常，Excel 按左上角渲染整块）。

**涉及**：`app.py`（新增 `write_multi_account_block`，改 `build_company_book` / `write_journal_sheet` 调用点）、
`static/app.js`（导出说明文案去掉「每账户一页」）、`static/index.html`（2.25.9）

**验证**：8766 隔离副本导出——广东南方 6 账户 171×22，期初/借/贷/期末逐账户与目录核对一致；
跨年 2025-06~2026-12 年份分隔行正确、余额链跨行引用无断；`type=journal` 单账户 7 列正常；
`acc=4:2026-01-01:2026-01-31` 单独期间正确拆页，目录跳转指向新页。

**提交**：本次

---

## 2026-12-07 方案 A：抽屉打开时把标签/备注折进摘要格（窄屏不再横向拖）

**背景**：上一版把 11 列全保留，但用户窗口 1257×669、抽屉 380 → 表格区只有 607px，
11 列要 931px，只能横向拖；用户选「A. 把标签/备注并进摘要下方」。

**做法**（`jrNarrow()` 判定：抽屉打开 **且** `innerWidth < 1440`）：
1. `journalRow()` 出两套结构：窄屏 7 格（勾选/日期/摘要/收入/支出/余额/操作），宽屏仍 11 格。
   两套分开渲染，`colspan` 用 `${nar?'6':'10'}` 之类同一处算，不会错位。
2. `jrInlineMeta(e)` 把 **单据号 / 标签 / 状态 / 凭证 / 备注** 折进摘要格下方（`.jr-inline`）；
   「已入账」是默认态不占位，只标「未兑现/未到账」；折叠区为空时不渲染 div。
3. 窄屏表头改短：收入（借方）→ 收入、支出（贷方）→ 支出、实际余额 → 余额（title 留全称）。
4. 段头/合计行的长文案在窄屏允许折行（`white-space:normal`）——它们原本把「日期+摘要」两列顶宽，
   是溢出的真正元凶；合计行的灰色说明文字直接隐藏。
5. 吸附/隐藏列那套彻底不要了；`jrScrollHint` 只差 >12px 才算溢出（边框取整不算）。
6. 抽屉开合与窗口跨 1440 断点时 `jrRelayoutForAgent()` 重绘并保住 `scrollTop`。

**实测**（1257×669，用户实机尺寸）：抽屉打开 → 表头 7 列、表格 607/607 **零横向滚动**，
余额 511,047.37 完整；合成数据验证折叠区渲染「🧾0001234 / 办公费 / 月度固定 / 📎2 / 📝备注」齐全；
组合分录父行 7 格、明细行 7 格对齐；1500×900 抽屉打开仍是 11 列（不折叠）、`overflow-r` 不触发。

**涉及**：`static/app.js`、`static/style.css`、`static/index.html`（2.25.15）
**提交**：本次

---

## 2026-12-07 导出二次调整：收入/支出替换借贷方 + 多公司定期汇总成一个 sheet

**需求**（用户原话）：「表格改成收入支出替换借方贷方，然后涉及多个公司的定期的需要再一个定期sheet里面，按公司列明细，最后那个集团资金归集不需要你加进来」

**改动**：
1. 账页表头「借方 / 贷方」→「**收入 / 支出**」，新版 `write_multi_account_block` 与旧版 `write_account_block`
   （`收入（借方）/支出（贷方）` → `收入/支出`）一起改；语义不变，仍是 `debit=收入(绿)、credit=支出(红)`。
2. 定期存款页加「序号」列（参考表有），列序变为
   序号/公司/银行/定单号/币别/本金/定存期/年利率/开始日期/到期日/总天数/到期利息/状态/备注。
3. **多公司导出时，定期不再每家一页**：`build_company_book(dep_in_book=False)` 让公司工作簿不写定期页，
   另生成 `定期存款汇总_{期间}.xlsx` 放进 zip——单 sheet，按公司排序，每家公司一组明细 + 「小计（折 MOP）」，
   末尾「合计（折 MOP）」。只导一家公司时仍在本公司 Excel 里出独立「定期存款」页（原行为）。
4. 汇总页样式：标题「集团定期存款汇总」+ 期间/生成时间/公司数/存单数说明，表头深蓝、冻结表头下、
   打印重复表头、小计 `EAF1F8`、合计 `DCE6F1`，折 MOP 用「设置 → 汇率」。
5. **没有新增「集团资金归集」页**——参考表里有这一页，用户明确不要，未复刻。

**坑**：
- `write_deposits_sheet` 原来靠 `wb.active` 取全局工作簿，新增 `target` 参数后必须用 `wb2 = target or wb`，
  否则汇总页会写进正在导出的公司工作簿；
- 折 MOP 小计要按行累加 `本金 × 汇率`，不能用「本金合计 × 汇率」（多币种会错）；
- 汇总页只有 1 家公司时不再插小计（小计＝合计，重复），但合计行保留。

**涉及**：`app.py`（`write_deposits_sheet` 重写、`build_company_book` 加 `dep_in_book`、全量导出分支加汇总工作簿）、
`static/app.js`（导出说明与勾选行文案、计数提示）、`static/index.html`（2.26.1）

**验证**：8766 隔离副本
- 单公司 12（1 张存单）→ `目录/日记账/定期存款/现金盘点`，表头「收入/支出」，序号列正常；
- 多公司 2,12（6 张存单）→ zip 内两家公司 xlsx 均无定期页，另有 `定期存款汇总_*.xlsx`，
  南粤 5 张 HKD 小计 21,787,643.09（=21,153,051.54×1.03）、广东南方 CNY 小计 621,073.60（=507,537.47×1.2237）、
  合计 22,408,716.69，与手算一致；
- 多公司但只有一家有存单（12,11）→ 汇总 1 家 + 合计行；`dep=0` 取消全部定期 → 不出汇总文件；
- `type=deposits` 单独导出全部公司 6 张，序号 1~6，不受影响。

**提交**：本次

---

## 2026-12-07 新增「导出网页版」：单文件 HTML 账页

**需求**（用户原话）：「除了导出excel能不能直接导出和我日记账一样的阉割版html，只需要可以选公司，选日期，显示需要的流水就行了」

**方案**：新增 `GET /api/export/html?companies=2,12&from=&to=`，返回一个自包含 `.html`（无外链、无后端依赖），
内嵌全部公司 / 账户 / 已入账流水，浏览器里渲染。

- 版式与 Excel 账页同构：`月 | 日 | 摘要 + 每账户一组「收入 | 支出 | 余额」`，
  两行表头（年度 / 摘要 / 账号·币种·银行 / 月·日 / 收支余），期初余额作首行，余额逐行累计，跨年插年份分隔，末尾本期合计。
- 顶部工具条：**公司下拉、起止日期、账户多选 chips、打印/存 PDF**；打开后任意切公司、改日期、勾账户，全部前端过滤重算，不用回服务器。
- 口径与 Excel 一致：只含已入账流水（`pending=0`），金额为原币；票号 / 备注作为摘要下方小字，且与摘要重复时不重复显示。
- 打印：`@page{size:A3 landscape;margin:8mm}`，隐藏工具条，`thead` 重复、`tr` 不跨页切断；摘要列 32% 宽，账号表头允许折行。
- 文件名走 `filename*=UTF-8''`，中文公司名不乱码。

**实现**：新模块 `html_export.py`（`TPL` + `build_html()`），app.py 只负责取数（`get_db()`、按公司查账户与流水）；
前端在「导出」弹窗加「🌐 导出网页版」按钮，`doMasterExport(kind)` 按 kind 分流，HTML 只传 companies / from / to。

**坑**：
- `Response(page, mimetype='text/html; charset=utf-8')` 会得到重复的 `charset=utf-8; charset=utf-8`，直接 `Response(page)` 即可（Flask 默认补）；
- 内嵌 JSON 必须 `.replace('</', '<\\/')`，否则数据里出现 `</script>` 会截断脚本；
- 打印时 `td.d{min-width:0}` 会把摘要列压成两行、账号文字把列撑宽，需给摘要 `width:32%` + `thead th.acc{white-space:normal;word-break:break-all}`；
- 表头无账号的账户（库存现金）不要再拼币种，否则出现「库存现金（人民币）（CNY）」。

**验证**：8766 隔离副本 + 真实库各导一次；Edge headless 断言
广东南方 6 账户 160 笔，期初 151.10 / 1,027,569.32 / 0 / 593,666.72 / 502,750.00 / 530.87，
期末 1,650,250.99 / 140,806.42 / 277,051.84 / 507,537.47 / 231.00，与 Excel 账页逐格一致；
多公司文件切公司后表头 / 账户 / 笔数正确切换，改日期 2026-11 后笔数与期初同步重算；
`page.pdf()` A3 横向 4 页，表头每页重复、无跨页断行。

**涉及**：`html_export.py`（新增）、`app.py`（新路由 + import）、`static/app.js`（弹窗按钮、doMasterExport 分流、文案）、`static/index.html`（2.26.2）

**提交**：本次

---

## 2026-12-08 账页顺序：同一天里「集团下拨」自动收入排在对应支出之前

**现象**：勾了「集团下拨」的支出，当天流水里是「支出 11,232.85 → 实际余额 -11,232.85」在上面，
自动补的「收集团资金下拨 11,232.85 → 余额 0.00」在下面。用户要求「先下拨，再支付」——
账上应该先看到集团把钱拨进来，再看到这笔钱花出去，余额从 0 往上加，不该先蹦出一个负数。

**原因**：`/api/entries` 用 `ORDER BY date, id`，自动收入是勾选后才 INSERT 的，
id 必然比它对应的支出大，所以同一天里排在支出后面。余额列又按这个顺序累加。

**解决**：新增模块级常量 `ENTRY_ORDER`（app.py 顶部），把「这对流水」的锚点定在支出那条的 id 上：

```sql
ORDER BY date,
  CASE WHEN group_in=1 AND group_link>0 THEN group_link ELSE id END,
  CASE WHEN group_in=1 THEN 0 ELSE 1 END,
  id
```

- `group_in=1` 只挂在自动生成的收入上，且 `group_link` 指回支出，所以整库只影响这一对；
- 收入借用支出原来的位置，并抢在它前面 → 其余流水的相对顺序一律不动；
- 三个账页取数点统一改用该常量，保证「界面看到的」与「导出的」顺序、余额完全一致：
  `list_entries`（/api/entries，界面日记账）、`export_excel` 的 `write_account_block`（Excel 账页）、
  另一个账页导出里的逐账户取数。
- 只动后端 SQL，前端未改，`static` 版本号不动。

**验证**（生产库副本 `%TEMP%\jbtest_ord` + 8797 隔离实例，真实库零写）：
- `/api/entries?account_id=31`：收 2961 在支 2882 之前；与旧口径 `(date, id)` 逐位比对，
  全账户 1734+ 笔里**只有这两个位置互换**，其余完全不动；
- `/api/export/excel?type=journal`：收入行在第 8 行、对应支出在第 35 行，收入在上；
- Edge headless(CDP) 真渲染日记账：`收集团资金下拨 6,762.50 → 余额 6,762.50`、
  `付林维悦、黎芊荷双薪 6,762.50 → 余额 0.00`，多组流水均为「先下拨后支付」。

**涉及**：`app.py`（`ENTRY_ORDER` + 3 处 ORDER BY）

**提交**：本次

---

## 2026-12-09 Agent 过几轮就「忘记」用户传过的附件

**现象**：上传对账单 / 回单后第 1 轮能正常分析，再追问几轮，模型开始说「你还没上传文件」
「请把文件发我」，或者把文件里的内容记错。

**原因**：附件全文只在用户发它的那一轮由 `build_user_content` 拼进 user 消息；
前端送进来的 `history` 只有 `{role, content}`，附件正文和 fid 都不跟着走，
`compact_history` 还会把更早的轮次压成 70/90 字摘要。服务端也没有「本会话有哪些附件」
的记录，所以下一轮模型手上只剩一句「请看我上传的附件」。

**解决**：
- 前端 `agentSend` 汇总本会话所有消息里的附件 fid（上限 20 个，过滤 tmp 占位），
  每轮请求多带一个 `session_atts` 字段；
- 服务端 `chat_stream` 用新增的 `agent_files.load_meta`（只读 json，不转图片 base64）
  还原元数据，`run_agent_stream` 新增 `session_atts` 参数，由 `atts_block()` 生成
  「## 本会话上传过的附件（跨轮次有效）」放进系统提示：文件名 / 类型 / 大小 / fid /
  120 字摘要，并明确告诉模型不要回答「你没上传过」；
- 新增只读工具 `read_attachment(fid, keyword, offset, limit)`（`agent_extra.py`）：
  追问文件里的具体行、金额、日期时现读全文或按关键词取片段；`pick_tools` 把它设为常驻工具，
  裁剪轮次（context）也能用；
- 图片兜底：本轮没带图、但用户说「这张图 / 截图 / 那张回单」且模型支持视觉时，
  `carry_images()` 从会话附件里把最近一张图片重新放进本轮 user 消息，并标注「此前上传」；
- `static/index.html` 的 `app.js?v=` 升到 2.27.2。

**验证**（真实库副本 `%TEMP%\jbtest_att`、`jbtest_e2e` + 8766 隔离实例 + 本地假模型 8799，真实库零写）：
- 单元：第 1 轮 user 消息带 `【附件：对账单12月.csv】` 全文，第 2 轮不带全文但系统提示仍有附件清单；
  `read_attachment` 全文 / 关键词命中正常；`pick_tools([], False)` 仍保留 read_attachment；
  图片 + 「这张截图里的金额是多少」时 user parts 里出现 image_url；断言全过；
- 端到端：两轮 `/api/agent/chat/stream`（第 2 轮只带 `session_atts`），抓本地假模型收到的请求，
  确认两轮系统提示都有「本会话上传过的附件 + 文件名 + fid」，第 2 轮 user 消息是纯文本、不重复塞全文。

**涉及**：`agent_files.py`（`load_meta`）、`agent_core.py`（`atts_block` / `carry_images` /
`pick_tools` / `build_user_content` / `run_agent_stream` / `chat_stream`）、
`agent_extra.py`（`read_attachment`）、`static/app.js`、`static/index.html`

**提交**：本次

---

## 2026-12-09 日记账默认账户：记住每家公司上次看的账户

**现象**：切到另一家公司再打开日记账，总是落在现金日记账（库存现金），要手动切回常用银行账户。

**原因**：`renderJournal` 在 `S.jr.accId` 为空或不属于当前公司时直接取 `coAccs()[0]`；
账户顺序是 `company_id, sort, id`，有的公司现金账户排在前面。
真正「上次看的账户」只存在 sessionStorage（同一标签页有效），切公司 / 新标签页就丢。

**解决**：
- 新增 `jb.jrAcc`（localStorage）：按公司 id 记上次打开的账户，「全部公司」另记 `all`；
- `renderJournal` 解析账户的顺序改为：当前有效账户 → 该公司上次看的账户 → 第一个银行账户 → 第一个账户；
  解析成功后 `jrAccRemember()` 落盘（账户选择器点选、看板跳转、现金页跳转都会记住）；
- 切换公司时仍清空跨公司的账户，由 `renderJournal` 按新公司记忆恢复；
- `static/index.html` 的 `app.js?v=` 升到 2.27.3。

**验证**（8765 线上 + 无头 Edge CDP，新建临时用户目录，真实库只读）：
- 公司 2（7 个账户）首次打开落在「澳门华人银行葡币支票户」（银行），不再落到库存现金；
- 点选「澳门华人银行港币支票户」后 `jb.jrAcc={'2':5}`；切到公司 10 再切回，账户恢复为 5，
  顶部账户条显示「澳门华人银行港币支票户（HKD）」。

**涉及**：`static/app.js`（`jrAccRemember` / `jrAccLast` / `renderJournal`）、`static/index.html`

**提交**：本次
---

## 2026-12-09 Agent 习惯记忆：把「以后都这样」记住，下次自动照做

**需求**：用户交代过的长期偏好（导出格式、常用摘要、默认账户、记账口径）每轮都要重说，
Agent 过几轮就忘；要求自己从对话里提炼，冲突时记住新的、忘掉旧的。

**解决**：
- 新增 `agent_memory.py`：`data/agent_habits.json` 存 `{id, cat, key, value, source, created_at, updated_at}`，
  按 `cat + key` upsert；`supersedes` 可点掉互相矛盾的旧条；上限 60 条、单值 400 字；
- 三类范围：`format` 回答与导出格式、`common` 常用摘要/对方/标签、`rule` 记账口径与默认账户；
  一次性要求不记；
- 工具：`remember_habit` / `list_habits` / `forget_habit`（不改账本，不进 `WRITE_NAMES`，
  只读轮次也常驻在 `pick_tools` 的 keep 里，任何一轮补一句「以后都……」都能落盘）；
- `build_system` 把 `habits_block()` 放在 extra 最前，并写明「本轮明确指令优先」；
- `route_intent` 新增 `_RE_HABIT`（以后都/默认用/别再/记住…）→ agent 模式，路由徽章显示「记住你的偏好」；
- 系统提示新增「九、记住用户习惯」：只记三类、不记一次性要求、冲突用同 key 覆盖或 supersedes；
- 设置页新增「🧠 Agent 记忆」卡片：GET `/api/agent/habits`、DELETE `/api/agent/habits/<id>`，逐条「忘掉」；
- `static/index.html` 的 `app.js?v=` 升到 2.27.4。

**验证**（隔离数据目录 + 真实库副本 + 8766 实例 + 无头 Edge，真实库零写）：
- 单元：同 `(cat,key)` 二次写入是覆盖不是新增；`supersedes` 能删旧条；`block()` 分类输出；
  空 key 被拒；`agent.TOOLS` 里三个习惯工具已注册且不在 `WRITE_NAMES`；
  `pick_tools(['query_entries'], False)` 仍保留三个习惯工具；`build_system` 内含习惯段落；
- 路由：「以后导出都先给汇总表」「默认记在现金账户」「别再问我用哪个账户了」→ agent +「记住你的偏好」；
  「这个月支出多少」「最近 10 笔流水」不受影响；
- 端到端：`/api/agent/chat/stream` 说「记住：以后导出都先给汇总表，再给明细」→
  模型实际调用 `remember_habit` 两次，落盘只有 1 条（upsert 生效），回复「好，记住了…」；
- 前端：设置页卡片正常渲染（分类 + key：value + 忘掉按钮），点「忘掉」后列表即时刷新为空态。

**涉及**：`agent_memory.py`（新增）、`agent.py`、`agent_core.py`、`prompts/agent_system.md`、
`static/app.js`、`static/index.html`

**提交**：本次

---

## 2026-12-11 日记账：去掉多余说明文字，「已入账 / 未兑现」两段一眼分开

**现象**：日记账表格上方一长段口径说明，段头里也各带一句解释，读账时干扰大；
两段段头都是同一种灰底，已入账与未兑现只隔一行，扫一眼分不清。

**解决**：
- 删掉表格上方的整段说明（`按日期自动排序；表格分两段…`），以及「已入账」段头的
  「余额＝实际余额…」、「未兑现」段头的「含全部月份…勾选＝模拟…」两处长解释；
  只保留笔数、非本期笔数、收起/展开这些必要信息；合计行的「截至…扣除全部待兑付后」也删掉；
- 两段改用颜色区分：已入账段头蓝底蓝字 + 左侧蓝色粗条；未兑现段头琥珀底深棕字 +
  左侧琥珀粗条 + 3px 琥珀上边框；未兑现合计行改为浅琥珀底 + 琥珀上边框；
- `static/style.css` 的 `style.css?v=` 升到 2.27.5，`app.js?v=` 升到 2.28.2。

**验证**（隔离数据目录 + 真实库副本 + 8766 实例 + 无头 Edge，真实库零写）：
- 页面不再出现「按日期自动排序」整段说明，段头只剩「✅ 已入账（n 笔）」「未兑现 / 未到账（n 笔）」；
- 计算样式：已入账段头 `rgb(211,227,255)`，未兑现段头 `rgb(255,236,207)` + `3px #f59e0b` 上边框，
  未兑现合计行 `rgb(255,249,239)`；截图确认两段清晰分开，金额/余额不变。

**涉及**：`static/app.js`（`renderJournal`）、`static/style.css`、`static/index.html`

**提交**：本次

---

## 2026-12-11 「集团下拨」不再带备注：去掉说明文字，勾选后隐藏标签备注

**需求**：集团下拨这笔不需要备注；勾选框旁边/下方的解释文字也多余。

**解决**：
- `renderEntry` 的「⬇️ 集团下拨」标签只留复选框和标题，删掉「钱是集团拨下来的…」；
- 删掉勾选后显示的 `#grpInTip` 提示（「勾选后保存时，系统会在本账户自动补一笔等额收入…」）及其 JS；
- 「标签备注」字段加 `id="entNoteField"`；勾选集团下拨时隐藏该字段，取消勾选恢复显示
  （已填内容不清空，仅隐藏）；
- `static/index.html` 的 `app.js?v=` 升到 2.28.3。

**验证**（隔离数据目录 + 真实库副本 + 8766 实例 + 无头 Edge，真实库零写）：
- 新增流水弹窗：集团下拨标签文本只有「⬇️ 集团下拨」，页面无 `#grpInTip`；
- 勾选后「标签备注」块 `display:none`，取消勾选恢复；截图确认标签与电子凭证之间无备注框。

**涉及**：`static/app.js`（`renderEntry` + `groupIn`）、`static/index.html`

**提交**：本次



---

## 2026-12-14 新增「📇 档案库」页：对方单位 / 汇款人 / 收款人 全都能手工维护

**需求**：对方单位也要有档案可以维护；所有这类档案集中放在一个单独的页面里，能人工改。

**解决**：
- 后端 `app.py` 新增 `parties` 表（name 唯一 + note），并在 `entries` / `entry_items`
  的插入、改 party 上加 4 个触发器：记账时填的对方单位自动收进档案（`INSERT OR IGNORE`
  + 刷新 `updated_at`），老库首次升级时把已有单位名一次性播种进来；
- 新接口 `/api/parties`：GET（带 `usage_count`、支持 `?q=` 搜索）、POST（重名 409）、
  PUT（改名会同步改写 `entries.party` / `entry_items.party`，先改档案再改流水，避免触发器抢先插新名字撞 UNIQUE）、
  DELETE（只删档案，流水里的名字保留）；
- `payee.py` 列表加 `usage_count`；PUT 允许改 `company_id`（档案可在公司/集团通用之间搬）；
- 前端新页 `files`（侧栏「📇 档案库」）：三个 tab（对方单位 / 汇款人 / 收款人）+ 搜索，
  对方单位表格行内改名称/备注并保存、删除，新增卡片；汇款人/收款人列表带归属、银行、账号、
  已用笔数，新增/编辑走弹窗（票面那组地址账号 SWIFT 全在），删除前确认；
  页头放了「标签管理」「公司与账户」的快捷入口；
- 记账表单和票据上传面板的「对方单位」都挂上 `list="dlParties"`，候选来自档案库
  （`/#dlParties` 由 `loadPartyOptions()` 维护，记账保存后自动刷新）。

**验证**（隔离数据目录 + 真实库副本 + 8766 实例 + 无头 Edge，真实库零写）：
- 播种：126 条流水单位名进档案；POST 新增 200、重名 409；PUT 改名后流水 party 同步变成新名；
  DELETE 200 且流水不受影响；`?q=` 搜索只回 1 条；
- 触发器：直接 INSERT 一条 flow，`parties` 里立刻出现该单位；
- 页面：标题「档案库」，三个 tab 正常；新增→127 行；行内改名保存生效；搜索「浏览器」只 1 行；
  删除后从列表消失；收款人 6 行、编辑弹窗 13 个输入框；记账页 `#dlParties` 127 个候选；
  控制台 0 报错。

**涉及**：`app.py`（SCHEMA / init_db / 新接口）、`payee.py`（usage_count、PUT company_id）、
`static/app.js`（`renderFiles` 系列、导航、`loadPartyOptions`、点击分发、搜索监听）、
`static/index.html`（导航按钮、`#dlParties`、`app.js?v=2.28.4`）

**提交**：本次
