# 规则库约定

`catalog.json` 是规则路由清单，`common.json` 只保存双方言无差异的规则，`mysql.json` 与 `postgresql.json` 成对保存所有方言差异。每个加载路径都完整覆盖 154 个源条款。`schema.json` 定义规则文件格式。

加载顺序固定为：

- MySQL：`common.json` → `mysql.json`；
- PostgreSQL：`common.json` → `postgresql.json`。

只要语法、语义、支持范围、版本行为或整改方式存在差异，源条款就不得留在 `common.json`，必须拆成两条方言规则。官方规范索引见 `references/dialect-spec-sources.md`。

每条规则包含：

- `id`：稳定 ID，发布后不得复用；
- `source`：附件原始条款编号或 `project:` 项目规则来源；
- `level`：`prohibition | mandatory | recommendation | reference`；
- `gate`：`block | warn | info`；
- `scope`：适用对象；
- `dialects`：规则适用的数据库方言；
- `condition`：可验证的判定条件；
- `check`：`static | manual | hybrid` 及检测提示；
- `examples`：正反例；
- `remediation`：整改建议；
- `confirmation_required`：是否必须进入开发者确认流程。

## 自动门禁覆盖

`MYSQL-DML-001` 和 `POSTGRESQL-DML-001` 阻断直接执行的 `TRUNCATE`。MySQL 可执行注释中的直接语句同样检查。例程和动态 SQL 中的清理操作需要结合上下文检视。

归档 PostgreSQL SQL 应传入 `--archived-sql` 以启用 `POSTGRESQL-UPG-012`。整批重跑必须由隔离数据库执行器验证，静态检查通过不能代替重跑结果。

`check.kind=static` 表示 `scripts/sql_guard.py` 已实现自动判定，列入 JSON 的 `checked_rules`。带有 `check.review_gate` 的混合规则列入 `screened_rules`。候选命中按 `review_gate=warn` 输出，明确的违规分支仍使用规则定义的 `gate`。退出码由实际发现的 Block 决定。

字符集、引擎及分布式事务的候选命中需要结合部署配置和审批记录。可能承载 UUID 的主键列依据数据模型、生成方式或写入代码核实；业务编码可以使用字符类型。`POSTGRESQL-DDL-001` 的并发建索引要求需要结合生产环境、表规模和迁移事务配置评审。

归档门禁使用 `--archived-sql`。升级和回滚各自在同一个目标库连续执行至少两次，检查器按 `MYSQL-DBS-003` 和 `POSTGRESQL-DBS-003` 自动校验对应回执。多环境验证按声明的兼容需求单独执行，执行器真实性按 `SKILL.md` 核验。

回执采用 `{"version":1,"batches":[...]}`。每个批次包含 `dialect`、按实际执行顺序排列的 `files`（每项为 `{path,sha256}`）及按顺序记录前两次连续执行的两项 `runs`（每项为 `{database,success,schema_sha256,data_sha256}`）。`database` 为同一次隔离验证内的脱敏库标识。快照 SHA-256 为可信测试执行后采集的规范化结构和持久数据的摘要。升级与回滚分别形成批次，文件必须全部参与检查，且每个文件恰好有一条匹配的记录。执行器负责选择完整批次、前置版本和测试数据，并保证执行间无清库或还原。自动流水线应直接传递自身产生的回执，不接受代码差异附带的手写 JSON。

## PostgreSQL varchar 前向扩容

POSTGRESQL-UPG-005 默认阻断直接改类型。经开发者确认锁影响后，可信隔离库执行器可在原有 `--migration-evidence` 配对批次内提供 `widenings` 数组。每项绑定升级 DDL 文件、从 1 开始的行号、完整单行语句、表名、列名及本次语句执行前后实测类型。以下仅说明字段格式。

```json
{"path":"sql/upgrade/20261215/ddl.sql","line":2,"sql":"ALTER TABLE t_asset ALTER COLUMN name TYPE varchar(256);","table":"t_asset","column":"name","before":"character varying(64)","after":"character varying(256)"}
```

执行器在前版数据库首次执行时核对目标 schema、同一表和列身份，读取 PostgreSQL 内建类型及长度（如 `format_type(atttypid, atttypmod)`）。不可使用当前基线、回滚 SQL、注释或手写声明猜测旧类型。重复执行继续按归档规则验证。缺少可信执行器或无法确认类型时不得填写该项。脚本摘要、往返结构、数据和语法核验仍然必需。

仅支持普通未引用表名和列名、单动作 ALTER TABLE，原类型为有界 varchar(n)，目标为更大的 varchar(m) 或 text。支持 character varying 同义写法。等宽、前向缩容、无界来源、USING、混合动作均不放行。成功扩容记录为 `verified-widening`。单独验证前向扩容时，现有回执格式不变。

## PostgreSQL varchar 原长度恢复

仅允许同一批次内唯一匹配的 `varchar(n) → varchar(m) → varchar(n)`，其中 `m > n`。扩为 text 后缩回、普通缩列及其他类型转换仍然阻断。旧的 `operations` 不能授权 PostgreSQL 改类型。

可信执行器在同一隔离库中采集两次 ALTER 前后的实际类型和对象身份。保留版本 1 回执的文件、摘要、方向、方言、语法验证和结构及数据往返校验。在批次的 `widenings` 和 `restorations` 中各记录对应动作，后者不再重复写入 `operations`。以下为批次字段示意，行号从 1 开始，指向单独占一行的完整 ALTER 语句。

```json
{
  "widenings": [
    {"path":"sql/upgrade/20261215/ddl.sql","line":1,"sql":"ALTER TABLE t_asset ALTER COLUMN name TYPE varchar(256);","table":"t_asset","column":"name","relation_oid":16390,"attnum":2,"before":"character varying(64)","after":"character varying(256)"}
  ],
  "restorations": [
    {"path":"sql/rollback/20261215/ddl.sql","line":15,"sql":"ALTER TABLE t_asset ALTER COLUMN name TYPE varchar(64);","table":"t_asset","column":"name","relation_oid":16390,"attnum":2,"before":"character varying(256)","after":"character varying(64)","transactional":true}
  ]
}
```

- `relation_oid` 与 `attnum` 分别为同一数据库中实测的表 OID 和列序号，均为正整数。执行器须确认目标 schema 正确，前后对象身份不变，且能读取整表数据。
- `transactional` 仅在执行器确认以下三个语句在同一事务内连续执行时记录为 `true`。Liquibase 使用同一事务的回滚 SQL 并关闭语句拆分。评估表锁和缩列开销，保留 `[destructive]` 评审标记。
- 回滚 DDL 文件仅包含以下保护和一次恢复，可有前置单行注释和空行。锁模式、条件顺序、精确的 `format_type` 结果和原长度必须匹配。允许调整空白、美元标签及简单的异常消息。任意额外命令、提前退出、截断或未识别的保护写法均不能获得此项放行。

```sql
LOCK TABLE t_asset IN ACCESS EXCLUSIVE MODE;
DO $restore$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 't_asset'::regclass AND attname = 'name' AND NOT attisdropped
          AND format_type(atttypid, atttypmod) = 'character varying(256)'
    ) THEN
        RAISE EXCEPTION 'Unexpected column definition';
    END IF;
    IF EXISTS (SELECT 1 FROM t_asset WHERE char_length(name) > 64) THEN
        RAISE EXCEPTION 'Values exceed the previous limit';
    END IF;
END $restore$;
ALTER TABLE t_asset ALTER COLUMN name TYPE varchar(64);
```

成功恢复记录为 `verified-varchar-restore`，JSON 中的 `restorations`、`widenings` 和 `normal_rollbacks` 分开列出。检查器核对受检 SQL 与回执，执行器的身份、实际事务和快照来源由可信流水线保证。禁止手写通过声明。其他规则和归档重跑要求仍独立生效。

本地具备 PostgreSQL 16 工具时，可用非特权账号执行 `RUN_PG_INTEGRATION=1 python3 -m unittest discover -s tests`。测试在临时目录初始化仅监听本地 Unix 套接字的独立实例，并在结束时关闭。

## 维护规则

1. 规则变更通过 PR，不直接改消费方 submodule 内文件。
2. 新增规则使用新 ID；语义变化不得静默覆盖旧规则。
3. 运行 `python3 scripts/validate_rules.py` 验证每个方言路径的 154 条源覆盖、拆分对称性、方言路由、字段、枚举、ID 唯一性和 static/guard 对账。
4. 逐条审计结论见 `references/dialect-isolation-audit.md`；改变 common allowlist 时必须同步审计表和测试。
5. 更新 `CHANGELOG.md`，按 `MAJOR.MINOR.PATCH` 判断版本：
   - MAJOR：删除规则、改变既有规则语义或新增会让既有合规代码失败的 Block；
   - MINOR：向后兼容地新增规则、检测器或模板能力；
   - PATCH：澄清、误报修复、示例或文档修订，不改变门禁语义。
6. 合并后创建签名 tag（如 `v1.1.0`）和 GitHub Release。

`source` 可追溯附件条款或项目新增规则。以 `project:` 标记的项目规则单独计入规则目录，附件覆盖仍为 154 条。

`source` 仅用于追溯，不代表公共仓库可以转载受限原文。发布前应由规范所有者确认授权和脱敏范围。

对 upgrade 或 rollback 下按 YYYYMMDD 或 vMMDD 归档的批次，回执额外提供 history 数组，包含 previous 和一个或多个 applied 起点。每项记录 date、direction、role、原批次 batch、备份 backup_sha256、来源 provenance、恢复起点 start 及连续两次执行的 runs。成功用例 outcome 为 applied；受保护回滚使用 rejected-unchanged 并提供具体 guard，起点和两次结果必须一致。批次顶层 runs 必须来自一个成功的历史用例。

首版没有前一发布版时，初始化来源仍编码为 `role: "previous"`，`batch: "initial"`，不是新增 `initial` 角色。`date` 为该首版归档日期，`direction` 为实际受验方向；首版回滚样本从该初始化来源先执行首版升级，再记录连续回滚前的 start；`backup_sha256`、`start`、两次 `runs` 和来源字段仍必填。若源于派生副本，`provenance` 记录原备份摘要、派生脚本提交和摘要；同批仍另有 `role: "applied"` 的旧同日样本。普通前版使用其实际批次。回归正反例见 `tests/test_historical_evidence.py`。

路径识别覆盖稳定项目根内的嵌套文件。默认查找最近的 `.git` 工作区标记（支持 worktree 文件），从项目根、upgrade/rollback 或日版子目录调用时使用同一项目根，不把 Git 根外的检出父目录当成归档。非 Git 工程无歧义时以调用目录为根；调用目录或其祖先出现 upgrade/rollback 时必须用 `--archive-root <项目根>` 明确，不能静默按普通文件放行。显式根须为已有目录；Git 工程须等于该工作区根。成员文件必须位于根内，否则拒绝。

显式根不能扩大当前 Git 工作区边界。归档扫描入口和回执成员须标识同一个根内普通文件，入口及其根内父目录不得使用符号链接，拼写须与实际目录项一致，不能用解析后的普通目标或大小写别名掩盖日版路径身份。一次归档扫描不得重复传入解析到同一物理路径的文件。

v4.0.0 升级前提：执行账号须能读取 SQL 和回执，并列举项目根内相关父目录，以核对实际目录项身份。只有遍历权限、不能列目录的部署不受支持，门禁明确报目录列举权限不足并停止；升级时应先为校验账号配置最小所需目录读取权限。同一次回执校验按父目录复用子项名称集合，不因批量成员重复扫描同一目录；不同调用之间不共享缓存。

初始化来源不能使用 applied 角色冒充旧同日已执行库。历史起点和两次运行的 `success` 必须为 JSON 布尔 true；状态比较只使用 `database`、`schema_sha256`、`data_sha256`，运行序号、采集时间等额外元数据不影响判等，不能以数值 1 代替 true。

## 日期归档冻结（v5.0.0）

`G.KOO.04` 的 Git 上下文门禁由 `scripts/archive_history_guard.py --repo-root <Git根> --base <目标分支或提交>` 实现，MySQL/PostgreSQL 共用。它独立于 `sql_guard.py` 的 SQL 正文扫描和历史执行回执，提交/PR 必须同时接入。退出码 0 为通过、1 为日期归档违规、2 为 Git/输入/时区证据缺失。`--format json` 输出实际共同祖先、上海日期、检查文件及 findings。

日期固定取运行主机的实际 Asia/Shanghai 当天，不提供伪造今天的 CLI 参数。运行环境须提供 Git、Python 及系统 IANA 时区数据，缺失时失败关闭。识别 upgrade/rollback/archive 下的日期目录（含嵌套）及 SQL；目录本身替换为 Git 条目也检查。其他项目布局需要显式接入，不把未识别目录算作已核对。基准必须由可信目标分支提供，基于其与 HEAD 的 merge-base 默认核对暂存、工作区及未追踪差异；PR 必须加 --mode head 核对已提交树，不能用未提交的临时恢复为错误 HEAD 放行。恢复原件后的正确树允许提交修正；不因目标分支独有文件误判本分支删除。

当天日版和 baseline 可按既有流程更新；旧日版原件必须保留，缺陷修复追加当天，不提供单批批准或回放回执豁免。正常扫描或执行旧 SQL 不属于文件改写，因此历史库回放和已有版本发布不受此检查误拦。新增强制差异门禁及回滚冻结属于破坏性规则变更，升级为 MAJOR。

upgrade/rollback 的直接日版目录须为 YYYYMMDD；archive 允许合法中间目录，但已识别归档内 SQL 没有可验证日期或日期拼法错误时阻断。

### 未合入尾部日版

默认关闭。AIGC 可在守卫命令末尾传入 `--aigc-tail-resolver <程序> [参数...]`。程序和参数必须由可信接线固定，不从受检内容或比较基准拼接。仅发现同一过去日期 D 的新增普通文件候选时，在仓库根调用一次，标准输出须为 JSON 数组 `[目标分支当前提交OID, 中心main当前提交OID]`，两项均为完整哈希。解析失败、对象缺失、日期或历史无法核实均保留原冻结错误。`--base` 仅决定差异。

- 仅允许 `sql/{upgrade,rollback}/YYYYMMDD/aigc_service_{ddl,dml}.sql`。D 严格晚于两个当前树中 upgrade、rollback、archive 下的所有日版。任一侧占号即拒绝，双方均已撤回的日期可由独立新批次复用。占号不扫描主干历史，不推断部署回滚。
- 沿 HEAD 第一父链检查分支独有段。原路径首次出现须是单父提交新增的普通文件，作者时间换算到上海为 D。此后逐提交保持普通文件，逐路径核对受检快照。排除合并引入、删除再加、类型往返和 Git 的 -M 识别的改名迁入。首次新增同时删除或替换其他 SQL 类型时无法排除迁移，保守冻结。Git 无法证明不可见的来源或真实写入时间。
- 仅看当前历史，普通 rebase、cherry-pick、amend 和压缩均按改写后的首次作者日期判断，不依赖 reflog。相关浅切口须能证明位于分支独有段之前。只消除合格路径的旧日期错误，保留唯一日版、顺序、配对、结构批准和同库回放要求。

## 仓库重建来源（v5.1.0）

消费方选择单日版重建模式时，以 reconstruction 替代 history，不能填写伪造 backup_sha256。内容包括 date、direction、previous_batch、files（紧邻前版之前含该版的全部升级脚本，DDL→DML）、source_sha256（files 紧凑 JSON 的 SHA-256）、fixture（仓库内相对 path 及 sha256）、start。批次顶层 runs 仍为同一库连续两次执行的真实摘要。检查器重新读取脚本与夹具核对完整前缀、身份和摘要；旧 history 分支不变。本能力不证明实际部署数据或未归档旧同日修订兼容。


## PostgreSQL 单列退役（v5.1.0）

`--column-retirement <approval.json>` 只接受 [受控永久退役](../references/controlled-retirement.md#经明确批准的未上线-postgresql-单列退役) 定义的独立批准记录，并绑定受检文件、单文件前向 batch 和已校验的归档重跑回执。批准记录的 `change` 必须与归档中唯一的 `change-id` 一致，不接受逗号分隔的多个编号。仅豁免精确匹配的 POSTGRESQL-GUPG-003；其他方言、表退役、普通删列与正常逆操作保持原规则。JSON 输出 column_retirements 和 column_retirement_errors；无效批准返回 1。时间仅核对记录格式与先后，现场窗口和目标库的首次成功须人工核对，回放不签发执行批准。
