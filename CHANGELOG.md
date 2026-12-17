# Changelog

遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 与 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Added

- Liquibase context 允许列表新增 `poc_ext`。

### Changed

- 收紧 Liquibase 评审规则。context 移除 `demo`，每个大版本只使用一个 XML 和一个 tag，并保护已合入、已发布或已执行的 changeSet。

## [6.0.0] - 2026-12-16

### Added

- G.KOO.04 新增默认关闭的 AIGC 未合入尾部日版跨日修订。仅按当前两棵正式基准树、分支第一父链和原路径首次新增的上海作者日期判定，不能替代配对和回放。

### Changed

- 破坏性变更，按 MAJOR 发布。POSTGRESQL-UPG-005 仅接受可信迁移回执证明的有界 varchar 前向扩容及配套的原长度恢复。升级使用 `widenings`，恢复原长度另需 `restorations` 证明同批同列、同一事务内持锁核对类型及数据长度并精确还原。回滚直接改类型不再接受普通逆操作豁免。消费方升级前须检查已有回滚脚本。MySQL 不变。

### Fixed

- PostgreSQL 改类型按可执行语句首行匹配回执，避免上一条语句末尾的行内注释导致误放行。
- PostgreSQL 单列退役批准现在要求归档中的唯一 `change-id` 与批准记录的 `change` 严格一致。旧归档缺少编号时也无法取得该豁免。普通回放与正常逆操作不变。

## [5.1.0] - 2026-12-15

### Added

- 增加未上线 PostgreSQL 单表单列独立前向退役的窄范围批准绑定入口 `--column-retirement`，同步 G.KOO.06、POSTGRESQL-GUPG-003、导入来源及受控退役条款。仅完整单语句和独立批准、受检摘要、同库重跑全部匹配时豁免该项命中；保留其它方言、表退役、正常逆操作及其它门禁。窗口和目标身份、首次成功由人工核验，历史回放不重签现场批准。
- 增加仓库脚本重建来源的回执校验，支持消费方只验证本次日版，不要求外部备份。保留已有历史备份模式、同库双次快照、文件完整性与回滚证据规则。
- 增加 Liquibase XML changelog 规范及 Skill 加载入口，覆盖目录、changeSet、方言 SQL、回滚和发布评审。每个版本使用一个文件，默认归档到最新可追加版本，开启新版本前明确版本号。

## [5.0.0] - 2026-12-10

### Changed

- G.KOO.04 明确按 Asia/Shanghai 实际当天冻结以前日期的升级、回滚及历史归档 SQL，后续结构和必要预置变化只追加实际当天；当天日版可修订，baseline 继续维护终态。历史授权、摘要重签及执行回执不豁免。
- 提交与 PR 新增独立 Git 上下文阻断入口 archive_history_guard.py，覆盖提交、暂存、工作区、未追踪文件和重命名两端；基准或时区不可核实时失败关闭。SQL 正文检查、执行旧脚本和历史库回放保持原流程。新增阻断范围属于 MAJOR 变更。

## [4.0.0] - 2026-12-09

### Changed

- 归档重跑回执现在强制绑定前版和旧同日历史来源、备份摘要、批次方向及连续两次执行快照，拒绝缺失、重复或不完整历史记录。旧格式证据可能不再通过，新增阻断要求属于 MAJOR 变更。
- 固化日版前版历史库重跑、整链与 baseline 的完整结构及必要预置比较、修改前独立结构定义核验。必要预置仅排除创建和更新时间，同库重跑仍比较完整持久状态；要求记录首版和派生历史来源。消费方提供并绑定实际数据库证据，不以本指引冒充已执行。

### Fixed

- 显式归档根不得扩大当前 Git 工作区边界；拒绝符号链接、目录大小写别名及重复物理路径输入，并核对回执成员与实际扫描入口身份。
- 同次校验按父目录复用目录项，避免批量成员重复枚举；执行账号新增相关父目录的列举权限前提，权限不足时明确停止，升级部署见 rules/README.md。
- 嵌套日版文件仍强制校验历史来源；历史起点及两次运行逐一严格验证布尔成功标记和快照必需字段，仅按数据库、结构和持久数据判等，忽略运行序号等采集元数据。
- 将归档识别绑定稳定 Git 工作区根，支持根及子目录调用；非 Git 歧义位置要求显式 --archive-root，避免检出父目录误判和子目录漏验。初始化来源不可冒充旧同日已执行样本。
- 明确首版初始化来源使用 previous 角色与 initial 批次，补充正反例。统一 VERSION、发布说明和变更记录中的正式版本。

## [3.1.0] - 2026-12-06

### Added

- 增加未上线 PostgreSQL 指定表永久退役的明确批准路径。准确执行批准与依赖清单证据齐备后，允许将结构和依赖核验置于执行前步骤，归档 SQL 使用原生 DROP TABLE IF EXISTS ... RESTRICT。缺批准、摘要不符或范围外自动依赖未获批准仍 Block。
- 保持同库前向重跑、非法状态拒绝及范围外数据保护，例外不适用于生产或未确定环境。此为受控的新增能力，版本升级为 MINOR。

## [3.0.0] - 2026-12-05

### Added

- 禁止通过 `TRUNCATE` 清除表数据。MySQL 与 PostgreSQL 的静态门禁新增阻断规则，属于 MAJOR 变更。

- PostgreSQL 归档 SQL 新增 `--archived-sql` 静态阻断无保护的新增列。归档门禁通过 `--archive-replay-evidence` 强制校验整批 SQL 同库重跑和结构及数据快照，缺证据、失败或快照不一致均阻断。新增 Block 属于 MAJOR 变更。

- 支持按批次读取可信迁移往返回执，对已经验证且定位明确的回滚逆操作单独判定。

### Changed

- 增加精确批准的受控永久退役路径：保留目标身份、删除前守卫、同库前向重跑和范围外数据保护，不要求该批次反向制品；仅 PostgreSQL-UPG-002 明确支持免改名观察，其他方言规则不豁免。普通批次与静态规则保持原强度。该条款改变既有规则语义，属于 MAJOR 变更。

- MySQL 和 PostgreSQL 的服务隔离规则明确由部署或连接配置提供数据库、账号、schema 和搜索路径，并更新示例。
- 新增归档 SQL 人工 Block 门禁，禁止在文件内指定目标环境。新增阻断条件属于 MAJOR 变更。

### Fixed

- 澄清归档重跑证据要求。升级和回滚各自在同一个目标库连续执行至少两次是门禁必需项，多环境验证按兼容需求单独执行。
- 支持 PostgreSQL UTF-8 裸标识符中的组合字符，保留主键列名的非 ASCII 大小写和 Unicode 写法差异。
- PostgreSQL 的列名、类型及表达式中的 `engine`、`charset` 和 `auto_increment` 可以通过同名 MySQL 表语法筛查。
- PostgreSQL 模式发现 MySQL 表选项、列属性、MySQL 特有的 `ALTER TABLE` 子句或反引号标识符时输出 `POSTGRESQL-TAB-001` Warn，提示复核数据库兼容性。
- PostgreSQL 自增门禁按实际主键约束关联列，普通同名列、非主键自增列和带引号的约束名称可以通过。

## [2.0.0] - 2026-11-21

### Added

- 附件 154 个编号条款的完整可追溯目录。
- MySQL 与 PostgreSQL 独立差异规则，覆盖编码、排序规则、表实现、时间、长文本索引、主键、在线索引、分区和批处理。
- 静态门禁 `--dialect mysql|postgresql|auto`，方言不明确时阻断方言结论。
- 标准 Markdown 条款导入工具和跨文件目录校验。

### Changed

- 规则目录改为 `common.json` 加一个方言文件的加载模型。
- 修复字符串内 `where`、CTE `select *`、字段类型修改及新增 NOT NULL 字段等漏检。
- 这是门禁语义破坏性升级，消费方必须通过显式 submodule PR 升级。

### Fixed

- SQL 门禁只按顶层主语句识别 DML，避免 `FOR UPDATE`、列属性和 CTE 子查询误报。
- 覆盖 PostgreSQL `ALTER COLUMN`、表级 serial/identity 主键、临时表和 CTE INSERT。
- 按方言处理 `#`，检查所有 MySQL 字符集声明，并将 PostgreSQL 并发索引保留为上下文相关的 hybrid 规则。
- 公共规则严重级别读取完整条款，正反例改为可执行 SQL 或具体证据场景；`static` 与脚本实际覆盖保持一致。
- 修复 Markdown 导入器删除 `select *`、`count(*)` 中星号的问题，并增加语义快照测试。
- lexer 按 MySQL 5.7 与 PostgreSQL 16 分别处理 `--`、反斜杠字符串、`#` 和嵌套块注释。
- 递归检查 PostgreSQL data-modifying CTE，将 UUID 存储候选交由模型与写入路径复核，按类型声明位置识别方言，并校验静态门禁清单。
- 将 86 条重复政策归入公共层。每个方言加载路径包含 110 条共同政策及对应的 44 个方言源条款。
- PostgreSQL 允许 FULL OUTER JOIN 和 CROSS JOIN LATERAL。MySQL 检查省略 COLUMN 的删列语句，支持显式指定 NO_BACKSLASH_ESCAPES。
- 分离 DELETE 的 WHERE 门禁和索引建议。字符集、引擎、分布式事务的候选命中提示复核，命名中的数字及指定排版规则降为 Warn。
- 自动 finding 全部改用方言规则 ID，并增加跨方言 ID 泄漏、成对覆盖和 154 条审计表完整性测试。

## [1.0.0] - 2026-11-21

### Added

- 首版 SQL Governance SKILL，覆盖方案期与代码门禁两个触发场景。
- 四层规范模型与 Block/Warn/Info 门禁映射。
- 结构性变更和大批量数据变更的显式开发者确认机制。
- 24 条机器可读示例规则，覆盖命名、格式、建表、字段、索引、DML、事务、性能、升级、安全和归档。
- 方案期意见、门禁检视和开发者确认模板。
- git submodule 引入、克隆、升级、锁定、回退及多仓库一致性说明。
- 规则目录校验脚本，以及可对高置信 Block 返回非零退出码的静态 SQL 门禁脚本；均无第三方依赖。

[Unreleased]: https://github.com/loopbranch/sql-governance-skill/compare/v4.0.0...HEAD
[4.0.0]: https://github.com/loopbranch/sql-governance-skill/compare/v3.1.0...v4.0.0
[3.1.0]: https://github.com/loopbranch/sql-governance-skill/releases/tag/v3.1.0
[3.0.0]: https://github.com/loopbranch/sql-governance-skill/releases/tag/v3.0.0
[2.0.0]: https://github.com/loopbranch/sql-governance-skill/compare/v1.0.0...v2.0.0
[1.0.0]: https://github.com/loopbranch/sql-governance-skill/releases/tag/v1.0.0
