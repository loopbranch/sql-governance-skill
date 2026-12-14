# Liquibase changelog 规范

本规范适用于使用 Liquibase XML changelog 的项目。评审内嵌 SQL 时，按目标数据库同时应用公共规则和对应方言规则。

## 1. 目录与入口

```text
changelog/
├─ master.xml                  # 唯一入口，只做 include
├─ changelog_{version}.xml      # 版本文件，平铺
└─ changelog_{version2}.xml
```

- `master.xml` 只写 `<include>`，禁止放置 `<changeSet>` 或使用 `<includeAll>`。
- 每个版本只使用一个 `changelog_{version}.xml`，该版本的业务 changeSet 集中归档在同一个文件。
- 未明确要求开启新版本时，先检查 `master.xml` 的最后一个版本文件。若该版本尚未发布且版本 tag 尚未执行，把新的 changeSet 追加到该文件末尾的 `tagDatabase` 之前。
- 没有可追加的版本文件、最新版本已发布、版本 tag 已执行或状态无法确认时，先向开发者确认是否开启新版本及版本号，再写入迁移。明确指定新版本及版本号时，按指定版本创建文件。
- 新版本文件追加到入口末尾。已发布的 include 路径和顺序不得调整。
- SQL 必须内嵌在 `<sql>` 中。禁止使用 `<sqlFile>` 或独立 `.sql` 文件承载 Liquibase 变更。
- `logicalFilePath` 用于确定 changeSet 身份，写入后不得修改或删除。新 schema 无需设置该属性。
- 目录位置按各仓库实际结构调整，上述入口与组织规则仍适用。

## 2. changeSet 命名与作者

- 新业务 changeSet 的 ID 格式为 `{feature}-{seq}`。
  - `{feature}` 是需求或特性的短名，使用小写 kebab-case，与分支或 MR 标题中的特性名称一致。
  - `{seq}` 是从 `001` 开始的 3 位数字，在同一 schema 内全局唯一，跨版本继续递增。
- `author` 使用更改人姓名拼音，仅用小写字母和数字。禁止使用 `system`、`admin`、`root` 等非个人作者。
- 新业务 ID 禁止包含版本号、对象名、动作或日期。
- tag changeSet 的 ID 与 tag 相同。

```xml
<changeSet id="{feature}-001" author="{author}">
```

## 3. 粒度

- 一个 changeSet 只操作一张表，或一个函数、视图、触发器、类型等单个对象。
- DDL 与 DML 分开。建表、加列、加索引与数据回填应放在不同的 changeSet 中。
- 同一张表的一次数据回填或字典初始化放在一个 changeSet 中。
- 禁止在一个 changeSet 中操作多张表。跨表且必须原子执行的事务作为例外，在 MR 中说明，或改用独立的数据迁移脚本。
- 回填超过约 10 万行或预计锁表超过 5 秒时，使用 Liquibase 之外的数据迁移流程。

## 4. 版本标记

每个版本文件用 `tagDatabase` 标记版本边界，便于定位和按版本回滚。

```xml
<changeSet id="{version}" author="{author}">
    <tagDatabase tag="{version}"/>
</changeSet>
```

- tag changeSet 禁止包含 `<comment>` 或 `<rollback>`。
- tag 放在该版本的全部业务 changeSet 之后，位于版本文件末尾。
- tag 一旦用于某个版本，禁止复用或改名。

## 5. context

- 仅允许 `dev`、`sit`、`poc`、`uat`、`prod`、`demo`。
- 每个 changeSet 至多设置一个 context。省略 context 表示所有环境执行。
- 仅环境差异数据可以使用 context。禁止自定义 context，例如 `seed` 或 `catalog-upgrade`。
- 禁止用 context 静默跳过必须执行的迁移。

## 6. SQL 规范

- SQL 内嵌在 `<sql>` 中。函数和 `DO` 块设置 `splitStatements="false"`。
- 对象使用非限定名，schema 由连接配置决定。禁止写库名前缀。
- 事务由 Liquibase 管理。SQL 中禁止手写 `BEGIN;` 和 `COMMIT;`。
- SQL 关键字大写，标识符使用小写 snake_case。
- 表名使用 `{module}_{entity}`，索引名使用 `idx_{table}_{cols}`，唯一键名使用 `uk_{table}_{cols}`。
- 表和字段必须有注释。默认不建物理外键。
- PostgreSQL 禁止反引号、`ENGINE=`、`AUTO_INCREMENT`、`MODIFY COLUMN`、`IFNULL(`、`GROUP_CONCAT(` 等 MySQL 专用语法或函数。大表建索引使用 `CREATE INDEX CONCURRENTLY`，对应 changeSet 设置 `runInTransaction="false"`。
- MySQL 使用 InnoDB 和 `utf8mb4`。大表加列或加索引使用在线 DDL。

## 7. rollback

- 每个非 tag changeSet 必须包含 `<comment>` 和可直接执行的 `<rollback>`。
- 回滚必须精确还原本次变更。
  - 建表使用 `DROP TABLE`。
  - 加列使用 `DROP COLUMN`。
  - 加索引使用 `DROP INDEX`。
  - 插入数据按主键或业务键删除本次插入的记录。
  - 更新数据时恢复原值。
- 禁止使用 `TRUNCATE` 或无条件 `DELETE` 清空整表来回滚。
- 删表、删列、改类型等破坏性变更，在 `<comment>` 中标记 `[destructive]`，单独评审。
- 每次发布前完成 upgrade → rollback 往返验证，核对结构和持久数据是否恢复。

## 8. 不可变性与 checksum

- 已执行的 changeSet，其 ID、作者、SQL、回滚、文件路径和 `logicalFilePath` 均不得修改。
- 修正时新增 changeSet，写入反向或补充 SQL。
- 禁止使用 `clear-checksums` 或 `validCheckSum` 绕过校验。
- Liquibase 使用 MD5 checksum 检测变更。checksum 变化时核查 changeSet 内容和 Liquibase 校验算法版本。安全校验应使用独立机制。[Liquibase 官方 checksum 说明](https://docs.liquibase.com/community/user-guide-5-0-5/what-is-a-changeset-checksum)

## 9. precondition

- 优先使用 `tableExists`、`sqlCheck` 等状态型条件，避免依赖 `changeSetExecuted` 与 `changeLogFile` 组成的路径条件。
- 显式设置 `onFail`。`CONTINUE` 会跳过当前 changeSet，禁止用它静默跳过必须执行的数据迁移。
- 当 `master.xml` 的执行顺序已经保证基线状态时，通常无需额外的 precondition。

## 10. 评审检查清单

- [ ] 每个版本只有一个文件，新增 changeSet 已按第 1 节归档。
- [ ] 业务 ID 符合 `{feature}-{seq}`，`seq` 在同一 schema 内唯一。
- [ ] `author` 为更改人姓名拼音。
- [ ] 一个 changeSet 只操作一张表或一个对象，DDL 和 DML 分开。
- [ ] 非 tag changeSet 有 `<comment>` 和可执行的 `<rollback>`。
- [ ] 版本文件末尾有 `tagDatabase`。
- [ ] context 使用允许列表中的单一值。
- [ ] SQL 内嵌，未使用 `<sqlFile>` 或独立 `.sql` 文件。
- [ ] SQL 符合目标方言，PostgreSQL 不含 MySQL 专有语法。
- [ ] 表、列、索引的命名与适用的注释要求均符合规范。
- [ ] 已执行的 changeSet 保持原样。
- [ ] 已完成 upgrade → rollback 往返验证。

## 11. 通用版本文件骨架

```xml
<?xml version="1.0" encoding="UTF-8"?>
<databaseChangeLog
    xmlns="http://www.liquibase.org/xml/ns/dbchangelog"
    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
    xsi:schemaLocation="http://www.liquibase.org/xml/ns/dbchangelog https://www.liquibase.org/xml/ns/dbchangelog/dbchangelog-latest.xsd">

    <changeSet id="{feature}-001" author="{author}" dbms="{dbms}">
        <comment>{变更说明}</comment>
        <sql splitStatements="false"><![CDATA[
            -- 本次变更 SQL
        ]]></sql>
        <rollback>
            <sql splitStatements="false"><![CDATA[
                -- 回滚 SQL
            ]]></sql>
        </rollback>
    </changeSet>

    <changeSet id="{version}" author="{author}">
        <tagDatabase tag="{version}"/>
    </changeSet>
</databaseChangeLog>
```
