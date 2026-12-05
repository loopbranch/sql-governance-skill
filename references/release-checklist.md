# 正式发布清单

源码版本不是正式发布凭证。维护方应完成下列步骤后，消费者才可锁定目标规则。发布不自动批准任何业务 SQL。

## 发布准备与审批

1. 按 `rules/README.md` 判定 SemVer，核对 `VERSION`、`CHANGELOG.md` 和发布说明。v3.0.0 基于源码中已登记的 2.0.0 增加 MAJOR 规则变化；缺少历史 v2.0.0 标签不能成为覆盖历史版本内容的理由，也不补造过去的发布证明。变更日志日期为实际发行日期，跨日发行时先用 PR 修正准备日期。
2. 确认原规范与衍生规则的公开授权和脱敏范围；由真实规则所有者批准。CODEOWNERS 是维护职责声明，不是已取得审批的证明。
3. PR 运行 `Rules validation / rules-validation`，保护配置中的实际 check-run 名称为 `rules-validation`，以运行回执核对。本地对应命令为 `python3 scripts/validate_rules.py` 和 `python3 -m unittest discover -s tests -v`。评审绑定本次准确 head；修改后重新检查。
4. main 的保护应要求 PR、至少一名规则所有者审批和上述状态检查，已有禁止删除/强推保护继续保留。PR 作者不能批准自己的 PR；需要另一位具有写权限且被指定为 CODEOWNER 的真实评审者，或由不同于规则所有者的真实作者提出 PR。不能使用机器人评论、聊天授权或代理评审伪造 GitHub APPROVED 记录。
   首次加入 CODEOWNERS 时，GitHub 读取的是 PR 基分支中的文件；main 尚无 CODEOWNERS，不能仅靠本 PR 新增的文件证明已取得所有者审批。应由不同于 `xinqin22` 的真实作者提交，并由 `xinqin22` 对准确 head 提交 APPROVED、回读验证审批身份与提交；或先由维护方明确另一位有资格的所有者及引导步骤。不得把 PR 作者自己的授权记录伪装成 GitHub 审批。首次合并后，后续 PR 才自动按 CODEOWNERS 请求并校验评审。
5. 保护、所有者批准和校验满足后合并发布准备 PR；获取实际合并 SHA。不要绕过保护直接推送 main。

## 签名与发行

1. 由维护者使用已有可信签名身份签署准确的发行提交。可采用 GPG 或 SSH，按组织既有可信公钥/指纹渠道验证；不提交、上传或索取私钥，不为通过检查临时创建自我信任的签名身份。
2. 在已批准且校验通过的发行提交上创建签名 annotated tag `vX.Y.Z`。本机命令为 `git tag -s vX.Y.Z <release-sha>`，随后 `git verify-tag vX.Y.Z`。SSH 验证还需受信任的 allowed signers；GitHub 展示 Verified 不能替代维护方对签名者授权的确认。
3. 推送已验证的标签后，回读远端 tag 对象及 peeled commit，确认与本地一致；已发布 tag 不移动、不复用。
4. 使用该已存在标签发布 GitHub Release，说明本版全部规则变化、MAJOR 影响、精确提交及测试回执。禁止依靠 Release 创建动作隐式生成未签名标签。
5. 回读 Release，确认不是 draft/prerelease，tag、发行提交、版本和正文一致；验证 PR #11 的受控退役规则确实在目标发行提交中。

## 消费者验收

- 验证 tag 签名、可信签名者、Release 状态及提交包含关系；任一缺失时停止升级。
- 通过独立可审阅差异显式提交 gitlink 升级，不跟踪浮动 main，不复制规则。
- 验证全部版本跨度的规则变化。受控退役仍需精确范围批准、目标身份、前置守卫、同库前向重跑及范围外数据保全证据，不能仅凭本次发行豁免。
