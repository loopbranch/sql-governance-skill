---
name: sql-governance
description: Detect and review MySQL or PostgreSQL design, code, migrations, schema changes, CodeCheck, commits, and PRs against shared portable rules plus dialect-specific rules. Use whenever work contains SQL, database access, DDL/DML, migrations, Liquibase changelogs, tables, columns, indexes, constraints, partitions, views, procedures, or triggers; structural and bulk-data changes require explicit developer confirmation.
metadata:
  short-description: SQL 规范检视与门禁
---

# SQL Governance

把本仓库视为 SQL 规则唯一事实来源。不要在消费方仓库复制或改写规则；消费方通过 git submodule 锁定本仓库 commit。

## 先判断是否触发

出现下列任一内容即触发：

- 方案、代码或分析涉及 SQL、数据库访问、DDL、DML、迁移、存储过程、视图或触发器；
- 变更包含 `.sql`、迁移目录、Liquibase changelog、ORM schema/model、原生 SQL、数据库初始化或数据订正；
- 用户要求代码检视、CodeCheck、提交、创建/更新 PR 或门禁检查，且差异涉及上述内容。

没有 SQL 行为时，说明“未触发 SQL 规范”后继续原任务，不制造无关意见。

涉及 Liquibase XML changelog 的设计、编写或评审时，读取 [Liquibase changelog 规范](references/liquibase.md)。按评审清单核对 changelog、内嵌的升级和回滚 SQL，以及发布验证证据。内嵌 SQL 按下文识别目标方言并应用对应规则。

## 先识别数据库方言

1. 优先读取项目配置、连接驱动、迁移工具和已有 DDL 中的明确证据，确定每个文件是 `mysql` 还是 `postgresql`。
2. MySQL 线索包括反引号标识符、表选项和列定义中的 `AUTO_INCREMENT` 或 `UNSIGNED`。PostgreSQL 线索包括 `::type` 转型、列定义中的 `jsonb` 或 `serial` 类型，以及 `CREATE INDEX CONCURRENTLY`。按语法位置判断，项目明确配置优先。
3. 方言不明确时只应用公共规则，并以 `Block: dialect-required` 停止方言合规结论，要求开发者明确选择 MySQL 或 PostgreSQL。不得默认按 MySQL，也不得把两种方言规则同时套到同一文件。
4. 一个变更同时包含两种方言时，按文件分别检查并在报告中分别汇总。

## 加载规则

1. 读取 [rules/catalog.json](rules/catalog.json)，严格按 `load_order` 加载：
   - MySQL：`rules/common.json` + `rules/mysql.json`；
   - PostgreSQL：`rules/common.json` + `rules/postgresql.json`。
2. 禁止对 PostgreSQL 应用 MySQL 的 `utf8mb4`、InnoDB、前缀索引或 `BINARY(16)` 要求；禁止对 MySQL 应用 PostgreSQL 的 `uuid`、`CONCURRENTLY`、GIN/GiST、父子分区索引要求。PostgreSQL 检视发现疑似混入的 MySQL 表语法时，按 `POSTGRESQL-TAB-001` 提示 Warn，并复核目标数据库兼容性。按 `POSTGRESQL-PK-001` 判定自增违规时，先确认该列实际参与主键，再检查其 `serial` 系列类型或 `IDENTITY` 属性。
3. 需要解释层级、自动化能力或例外时，读取 [references/severity-model.md](references/severity-model.md)。
4. 规则涉及语法、类型、标识符、注释、DML/DDL、事务、锁、索引或分区事实时，读取 [references/dialect-spec-sources.md](references/dialect-spec-sources.md)，并以其中对应版本的官方文档为准；项目策略可以更严格，但不得把“项目禁止”写成“数据库不支持”。
5. 需要判断某个源条款为何保留 common 或拆分时，读取 [references/dialect-isolation-audit.md](references/dialect-isolation-audit.md)。不得把已拆分条款的另一方言规则作为补充规则加载。
6. 只加载与本次 SQL 对象和阶段相关的规则；不要因未检查无关领域而声称全量合规。
7. `check.kind=static` 表示本仓库 `sql_guard.py` 已实现高置信自动判定；`manual` 必须收集证据；`hybrid` 先做静态筛查，再确认上下文。具体自动覆盖 ID 以 [rules/README.md](rules/README.md) 为准。
8. 对 SQL 文件运行 `python3 scripts/sql_guard.py --dialect <mysql|postgresql> <files...>`。退出码 `1` 为已实现规则命中 Block，`2` 为输入或方言错误；`--format json` 的 `checked_rules` 列出静态规则，`screened_rules` 列出带自动分支的混合规则。根据数据模型、运行配置和适用的审批记录复核 Warn，并在确认违规后按规则层级定级。

## 场景一：方案生成、编码与方案分析

1. 识别 SQL 对象、数据库方言和版本、运行环境、数据规模与变更类型。
2. 在生成或修改内容前，筛查是否属于结构性或高风险数据变更：建表；字段、索引、触发器、约束、外键的增删改；分区策略；大批量数据变更/订正；规则标记的人工确认项。
3. 命中时，使用 [templates/developer-confirmation.md](templates/developer-confirmation.md) 列明变更、影响范围、风险、回滚/备份方案和合规结论，然后停止相关 SQL 的生成、写入或执行。必须获得“确认 / 拒绝 / 修改方案”之一的明确答复；沉默、模糊答复和历史上对不同方案的确认均不算通过。
4. 确认后仅在已确认范围内继续；范围、对象、风险或实施方式变化时重新确认。
5. 按 Block、Warn、Info 输出方案期意见，使用 [templates/design-review.md](templates/design-review.md)。Block 未清零不得宣告方案合规。

开发者确认不是对规则违规的豁免。确认后仍须修复 Block；只有规则自身声明的例外且证据充分时，才可记录 `exception`。明确要求永久退役的批次按 [受控永久退役](references/controlled-retirement.md) 收集批准和前向证据；消费方须锁定已正式发布的规则支持，不能把本地草案当作通过。未上线 PostgreSQL 指定表的直接删除仅在受控永久退役条款要求的明确执行批准及证据齐备后实施；缺批准保持 Block。未上线单表单列的独立前向退役须额外传入 `--column-retirement <批准记录>`，按受控退役条款绑定原件和重跑；记录字段或回放成功均不替代现场人工批准与前置核验。

## 场景二：检视、CodeCheck、提交与 PR 门禁

1. 以目标分支为基线获取完整差异。日期归档先按 `G.KOO.04` 运行 `python3 scripts/archive_history_guard.py --repo-root <消费仓库 Git 根> --base <目标分支或提交>`，PR 已提交内容检查须加 `--mode head`；历史日期改写或缺少可靠基准立即 Block，再检查 SQL 文件、迁移、ORM/schema 及应用内嵌 SQL，并为每个入口记录方言证据。
2. 对命中规则逐条记录文件、1-based 行号、最小片段、规则 ID、原文条款、层级、判定证据和整改建议。
3. 使用 [templates/gate-report.md](templates/gate-report.md) 输出报告：
   - `prohibition` 或 `mandatory` 违规 => `Block`，退出/门禁状态为失败；
   - `recommendation` => `Warn`；`reference` => `Info`；
   - 无法静态判定但要求人工确认 => `Block: confirmation-required`，直到提供准确确认记录；
   - 已有明确、匹配当前方案的确认记录 => 记录证据，但仍独立检查规则合规性。
4. 不得用“未发现”代替“已检查”。报告必须列出检查范围、未检查项与限制。

若任务仅要求审查，不得替用户修改代码、执行 SQL 或代替开发者确认；只报告问题和门禁结论。

## 历史日期归档不可变

- `G.KOO.04` 以 **Asia/Shanghai 的实际当天**为界：今天之前的日期归档 SQL 默认禁止新增、修改、删除、重命名或类型替换，升级、回滚及旧归档同样适用。结构、字段长度和必要预置的后续调整必须追加实际变更当天的日版，不能回头改原建表或初始化语句。当天日版仍可修订，不得人为补历史日期或使用未来日期。
- 例如今天为 20261210，20261209 及更早目录的脚本必须保持原件。历史授权、修改摘要、重新签名或回放通过均不能豁免。需要修复时恢复原文件，在 20261210 补充升级与回滚，并同步当前 baseline。
- 日期守卫基于 Git 差异，本地检查暂存区、工作区及未追踪文件，PR 使用 `--mode head` 检查已提交树；恢复原件须允许提交修正，但工作区的临时恢复不能为旧的错误 HEAD 签发 PR 通过。重命名核对两端，不按 mtime、提交者时间或脚本注释决定日期。默认识别 `upgrade`、`rollback`、`archive` 下的日期目录及其 SQL，覆盖嵌套历史归档；upgrade/rollback 的日版目录必须使用 YYYYMMDD，已识别归档目录内的 SQL 无法核实日期时阻断，不能按普通文件静默放行。项目的其他日期归档布局须显式接入并核验。
- 仅显式接入可信目标解析程序的 AIGC 可按 [未合入尾部日版](rules/README.md#未合入尾部日版) 修订原路径。作者日期只用于该项判定，证据不完整仍冻结。
- 提交/PR 使用独立的 `archive_history_guard.py`，无 Git 根、可靠目标基准或上海时区数据时停止，不允许绕过。SQL 语法扫描不能替代它。正常读取、执行及从历史备份回放未变化的旧脚本继续允许；baseline 没有日版目录，不因这条规则冻结，仍须接受既有结构及必要预置一致性校验。

## 归档 SQL 可移植与重跑门禁

- MySQL 和 PostgreSQL 均禁止使用 `TRUNCATE` 清除表数据，命中 `MYSQL-DML-001` 或 `POSTGRESQL-DML-001` 即 Block。数据清理须单独核对范围、备份恢复方案和明确确认，使用符合既有删除规则的方式。静态门禁检查直接语句，检视时还须确认例程及动态 SQL 中没有执行该语句。

- PostgreSQL 归档 SQL 检视必须传入 `--archived-sql`，启用 `POSTGRESQL-UPG-012` 自动拦截无防重保护的新增列。整批执行验证覆盖所有语句，包括建改删索引、删列、约束以及 DML。
- 同库重跑是归档门禁必需项。升级和回滚分别从各自声明的前置状态开始，按该方向的归档批次原顺序，在同一个目标库连续执行至少两次。每次使用发布要求的事务边界，两次之间保留首次执行后的状态，禁止清库、还原或运行反向脚本。两次执行均须成功，第二次执行后的结构和持久数据须与首次执行后的预期一致。静态检查和升级回滚往返验证均不能替代同库重跑。
- 消费方明确声明验证范围及来源类型。历史备份模式保持原有前版和旧同日来源要求；仓库重建模式按仓库归档升级脚本建立紧邻前版，仅验证本次目标日版，不要求外部备份或旧同日副本。两种来源不得混淆，重建结果不能冒充真实部署状态。
- 仓库重建回执使用 reconstruction，绑定完整前置脚本有序路径与 SHA-256、前版批次、测试夹具路径与 SHA-256、实际执行前状态及连续两次结果；执行器按目标目录确定前版，首版明确 initial。更早脚本只用于建立起点，不因此要求逐版验收。回滚从本次升级后状态开始，同库双次执行及数据保护要求不变。
- 本次升级终态与直接 baseline 比较完整目标结构及必要预置。必要预置只排除创建和更新时间；同库重跑比较完整持久状态。无目标不启动日版回放，验证器自测可显式选最近日版。多目标策略必须由消费方明确，不能静默漏验。
- 最终结构还须与修改前的独立定义比较，绑定 PR/提交比较基准的 commit 和原始 DDL 摘要，不能只比较同时可修改的当前 baseline 和契约。缺少来源、漏测起点、必要预置不一致或未获本次明确结构变更授权的终态偏移均阻断；经明确批准的新结构演进应单独说明目标及批准证据，不得静默重设参考基准。
- 归档自动门禁调用 `sql_guard.py --archived-sql --archive-replay-evidence <回执> <文件...>`。可信隔离测试生成回执并传入此命令。回执覆盖所有扫描的归档文件，每个升级和回滚方向分别记录执行结果。缺失、文件哈希或方言不匹配、执行失败、不同库或快照不一致均触发目标方言的 `DBS-003` Block。回执结构见 [rules/README.md](rules/README.md)。

- 生成或检视初始化、升级、回滚、数据订正等归档 SQL 时，应用 `MYSQL-DBS-003` 或 `POSTGRESQL-DBS-003`。数据库、账号、schema 和 search_path 均由部署或连接配置提供，禁止出现在归档文件中。检查 SQL 正文、转储头部、注释、客户端指令、占位符和动态 SQL。
- 按声明的兼容需求单独执行多环境验证，并记录各环境的脱敏执行上下文和结果。通用归档门禁以同库重跑回执为必需证据。若兼容验证包含重跑，每个环境仍须在该环境自己的同一个目标库内完成两次连续执行。发现归档 SQL 含环境绑定时按适用的 `DBS-003` 规则记录 Block。

## 升级与回滚配对

- 默认按项目归档的同批、同方言配对 upgrade 和 rollback。审查从升级前状态开始，验证升级再回滚后表结构、约束、索引和持久数据一致。恢复升级前定义与恢复原数据均需要证据。仅精确批准的受控永久退役按上述专用路径验证前向终态，不要求反向制品和往返验证，其他批次仍按默认规则。
- PostgreSQL 直接改类型只允许 [已验证的 varchar 扩容](rules/README.md#postgresql-varchar-前向扩容) 和 [同批受保护的原长度恢复](rules/README.md#postgresql-varchar-原长度恢复)。恢复须由可信执行器证明同一列、同一事务内持锁检查类型和数据长度，并完整验证往返。禁止凭普通逆操作回执放行缩列。
- 其他已证明的正常逆操作只检查目标方言语法，沿用整批迁移的确认。单向删除存量对象、配对缺失、无法还原数据或证据不足时，仍按现有规则判定。业务演进例外需要开发者明确确认及对应脚本中的原因、范围和恢复说明。
- 可将可信隔离数据库测试的验证回执通过 `--migration-evidence <receipt.json>` 传给 `sql_guard.py`，同时传入整批脚本与回执所依赖的历史升级脚本。普通单文件扫描沿用现有判定。回执无效时门禁失败，不能用 SQL 注释或手写的通过声明替代。

## 判定与输出约束

- 同一根因只报一个主问题，可关联多个规则，避免重复噪声。
- 静态规则必须给出可复现证据；人工规则必须给出待确认问题和所需材料。
- Block 报告必须包含可执行的最小整改路径。
- 例外必须记录批准人/角色、范围、理由、有效期和证据链接；没有这些字段视为未批准。
- 不执行生产 SQL，不把生成 SQL 等同于获准执行，不泄露连接串、凭据或敏感数据。
- 报告必须写明 `dialect` 与版本；方言未知时不得输出“符合 MySQL/PostgreSQL 规范”。

## 维护与发布

维护规则或发布版本时读取 [references/submodule-integration.md](references/submodule-integration.md) 和 [rules/README.md](rules/README.md)。规则变更必须通过 PR，更新 `CHANGELOG.md`，按语义化版本打 tag；消费方只通过显式 submodule commit 升级。
