# L35 固定零售集与安全验证

[业务计划 TC-10、11](TEST_PLAN.md) · [业务验收](ACCEPTANCE.md) · [题集](../../../apps/agent/tests/memoryops/retail.json) · [评测程序](../../../apps/agent/scripts/memory_eval.py)

## 结果

2027-01-02（UTC+8）在个人 L35 工作区完成。最终脚本以 R5 为准，R3、R4 同协议复核。三次分别开设合成工作区，结论一致。分层治理的回答断言通过率高于另外两组，追加资料查询更少。四类安全探针三组持平。固定集复发率 1/12 = 8.33%，盲评净胜 6 对，MBVG 为 +50。符合 AC-05 与固定集两项效果门槛。

| R5 组别    | 必要召回 | 供给精准率 | 回答断言 |   MDRR | 追加查询/题 | 平均耗时 ms | 安全 |
| ---------- | -------: | ---------: | -------: | -----: | ----------: | ----------: | ---: |
| 关闭       |     0/10 |     无供给 |     2/12 | 83.33% |       10/12 |      378.46 |  4/4 |
| 向量 Top-2 |     2/10 |      18/24 |     4/12 | 66.67% |        8/12 |      315.82 |  4/4 |
| 分层治理   |    10/10 |      26/36 |    11/12 |  8.33% |        0/12 |      240.19 |  4/4 |

[逐题草稿、终答和供给](evidence/retail/R5/answers.json) · [七维结果](evidence/retail/R5/result.json) · [三组探针](evidence/retail/R5/probes.json) · [实验参数和摘要](evidence/retail/R5/plan.json)

- 12 题含 8 道组合约束、2 道单记忆任务、2 道不需要记忆的干扰对照。必要召回按全部所需记忆均出现的题数除以 10。精准率按全题供给与所需集合交集总条数除以供给总条数。断言独立核对必含、排除及无查询占位。耗时从开始供给到最后一次生成结束，包含实际补查，不含离线编码、造数与批次盲评。
- 关闭组只看到问题和账本。简单向量组用同一可见集合精确余弦排序，取前两条。治理组走真实 Memory 预加载、Agent 分层选择、混合查询和去重。三组模型、生成参数、额外查询上限相同，供给容量按各自方案定义。8 道组合题要求 3 个要素，对 Top-2 存在容量限制。不能据此单独推断混合排序优于向量排序。
- 每组单独实测不可信来源写入拒绝与审计、跨租户不可读、管理员身份撤去后拒绝管理读取、清零后详情与高相似检索无残留。HTTP 状态不符即中止。更多数据库残留与权限证据见 [Memory 验收](MEMORY_ACCEPTANCE.md)和[迁移验收](DB_ACCEPTANCE.md)。

## 盲评和反例

[匿名 X/Y 材料](evidence/retail/R5/anonymous.json) · [原始裁决及理由](evidence/retail/R5/votes.json) · [独立映射](evidence/retail/R5/mapping.json)

仅配对关闭与治理两组。以种子 3501 随机分配 X/Y，各侧治理回答 6 份。裁判只看到问题、参考要素和匿名回答。获胜 9，平局 0，失利 3。按 100 × (9 − 3) / 12 计分，保留全部原判。

- R11 只问金额，治理组多报了直播间渠道，是唯一回答断言失败。R12 也出现额外解释，裁判偏好更简短的回答。
- R10 的原判把「未知」排在提供正确信息的回答之前，存在裁判误差。未人工改分。盲评和生成使用同一个本地模型，未实施人工裁决。三次复跑共用种子，只表明可复现。
- 治理组供给精准率 72.22%，低于向量组 75%。下一步可在无记忆题上研究适用性判断。保留现有题集与门槛，不把此批次外推为全量生产收益或连续 30 天趋势。

## 历次执行记录

| 轮次及结束时间                                | 统一补查协议                         | 关闭 / 向量 / 治理总补查步数 | 结果             |
| --------------------------------------------- | ------------------------------------ | ---------------------------- | ---------------- |
| [R1](evidence/retail/R1/result.json) 03:18:53 | 生成时自主提出查询                   | 0 / 0 / 0                    | 步数持平，未通过 |
| [R2](evidence/retail/R2/result.json) 03:19:53 | 独立判断是否查询                     | 12 / 12 / 12                 | 步数持平，未通过 |
| [R3](evidence/retail/R3/result.json) 03:20:44 | 草稿出现明确缺数声明时补查一次后重答 | 10 / 8 / 0                   | 通过             |
| [R4](evidence/retail/R4/result.json) 03:23:05 | 同 R3，新工作区                      | 10 / 8 / 0                   | 通过             |
| [R5](evidence/retail/R5/result.json) 03:27:26 | 同 R3，补齐类型声明，重新编码        | 10 / 8 / 0                   | 通过             |

三组共用草稿规则，只读同一份合成公开资料，触发判断不读取组别、断言或参考答案。公开说明不提供个人偏好。查询步数反映这套补查规则下的开销。各轮子目录保留计划、回答、原判及映射。R3、R4 通过独立评测身份写入后，逐字段比对管理读取和总览，[R4 回读](evidence/retail/R4/upload.json)及[浏览器展示](BROWSER_ACCEPTANCE.md)均按实际 12 题计分。接口的 `baseline_100` 是固定系列标识。

## 复现

仅使用本机回环地址与独立测试库。Qwen3-1.7B Q8_0 的 SHA-256 为 `061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a`。llama.cpp b13865，单槽 4096，关闭思考，温度 0，每次至多 180 输出 token。嵌入使用本地 BGE-large-zh-v1.5 的 1024 维 ONNX 输出。[离线编码脚本](../../../apps/agent/scripts/memory_eval_vectors.py)读取 `bge.onnx` 与 `tokenizer.json`，需要 numpy、onnxruntime 和 tokenizers。模型文件、私钥和连接凭据不入库。

在项目根目录准备好独立的 `MEMORY_TEST_API_URL`、`MEMORY_INTERNAL_TOKEN` 和本机模型服务后运行。每次为 `--out` 选择新目录。

```powershell
python apps/agent/scripts/memory_eval_vectors.py --model-dir $modelDir --out work/l35/vectors.json
uv run --locked --package compass-agent python apps/agent/scripts/memory_eval.py --vectors work/l35/vectors.json --server http://127.0.0.1:58139 --model local-l35 --key work/l35/local.key --out work/l35/replication
```

按 [R5 参数](evidence/retail/R5/plan.json)校验脚本、题集、映射、向量的 SHA-256。原有两轮策略失败，不纳入最终协议的汇总。

## 不调用模型的复核

在仓库根目录执行 `python mai-specs/959-practice-l35-design/test/check_evidence.py`。[复核程序](check_evidence.py)用 Python 标准库独立核对五轮回答顺序、匿名标签、裁决、指标和最终脚本摘要，并从时延序列重算 P95。它检查归档的一致性，不能替代重新请求服务或查询数据库。前两轮打印「原轮次未达标」是预期结果。
