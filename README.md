# term-lock-translator

**把“术语一致、段落完整、数字/公式/否定不被改动”从口头承诺，变成可机器核查的交付物。**

面向科研长文献的术语锁定式翻译 Skill。不是又一个“翻译提示词”，而是一条带交付物、带门禁、带自检报告的流水线。

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB)
![Tests](https://img.shields.io/badge/tests-10%20passed-2E7D32)
![License](https://img.shields.io/badge/license-MIT-1F3864)

---

## 为什么需要它

科研人员用 AI 翻长文献，最怕的不是“翻错一句”，而是：

1. **术语前后不一致**：前面“神经网络”，后面“类神经网”；
2. **长文漏段/并段**：40 页论文翻完，少了两段没人发现；
3. **数字、单位、公式被“顺手优化”**：85% 变 85，`pH < 3` 变 `pH > 3`，否定词消失。

普通 Agent 的失败模式是：**翻得挺通顺，但错了你不知道。**
term-lock-translator 的目标不是“保证翻得更好”，而是**保证翻错时不会静默通过**。

---

## 四层锁定

| 层 | 机制 | 解决什么 |
|---|---|---|
| 术语锁 | 翻译前扫描全文，生成 `glossary.csv`；一个术语只允许一个锁定译名，并登记禁用变体 | 前后译名漂移 |
| 段落锁 | 全文分配 `P0001…Pxxxx`，记录段首、字符数与哈希；禁止合并、拆分、重排、省略 | 长文漏段 |
| 字符锁 | 数字、单位、公式、引用、专名先替换为 `⟦N001⟧` 占位符，译后还原并逐项核对 | 数字/公式被改动 |
| 语义锁 | 否定词（not/never/without）、情态词（may/likely）、限定词单独列为检查项 | 否定丢失、推测变断言 |

---

## 真实论文 A/B：我们如实报告

测试语料：Science Immunology、Science、Science Robotics 三篇 2026 年论文的“摘要 + 引言前 2–3 段”，共 **9 段 / 1,263 词**。
对照：普通提示词 **6 次**独立运行（每篇 2 次）vs Skill 全流程 **3 次**交付。

| 指标 | 普通基线 | Skill | 结论 |
|---|---:|---:|---|
| 硬性机器审计通过 | 5 / 6 | 3 / 3 | Skill 占优 |
| 跨运行术语同形率 | **45.0%**（9/20） | **100%**（20/20） | Skill 占优 |
| 数字/编号保留 | 57 / 57 | 57 / 57 | 平 |
| 段落对齐 | 9 / 9 | 9 / 9 | 平 |
| 领域术语硬错误 | 1 处（治疗指数→治疗窗） | 0 处 | Skill 占优 |
| 可复核产物 | 0 | 36 份（12/篇） | Skill 占优 |

**必须说清楚的两件事：**

- 这份数据**不支持“字面准确率碾压”**。57 个数字/编号双方全保留，9/9 段落双方全对齐。当前模型对显式数字和短段落已经很强。
- Skill 的确定性增益在**稳定性与可审计性**：基线每跑一次都在重新选术语（同形率 45.0%），Skill 把选择提前写死（100%）；基线把 `therapeutic index` 译成“治疗窗”，Skill 的 C6 在交付前直接判 FAIL。

> 最终报告不采用 50%，但在口径说明里记录它为什么被修正：初版按“译名集合 + 子串匹配”统计，会把 `标准治疗方案` 误算成 `标准治疗`、把单次运行内的多种写法合并，得到虚高的 50.0%。改用**逐次出现序列**口径后为 **45.0%（9/20）**，误差原因写进了报告正文。

完整数据与逐条解释见 [GAIN_Report.pdf](deliverables/GAIN_Report.pdf)（9 页）。

---

## 交付物

| 文件 | 内容 |
|---|---|
| [GAIN_Report.docx](deliverables/GAIN_Report.docx) / [.pdf](deliverables/GAIN_Report.pdf) | 真实论文 A/B 报告：实验设计、机器审计、术语稳定性、失败案例、局限 |
| [Bilingual_Sample.docx](deliverables/Bilingual_Sample.docx) / [.pdf](deliverables/Bilingual_Sample.pdf) | 三篇论文“摘要 + 引言”双语对照，P0001 编号，术语表节选 |
| `examples/real-papers/` | 每篇的源文、双语稿、术语表、QA 报告、基线运行与审计结果 |
| `docs/archive/short-abstract/` | 早期 54 词短摘要实验（已归档，仅作演进记录） |

---

## 快速开始

```bash
pip install -r requirements.txt

# 1) 输入整理：PDF / DOCX / TXT / MD → 带 P0001 编号的源文
python scripts/prepare_document.py \
  --input paper.pdf \
  --out-dir work/corpus/paper

# 2) 翻译（由 Agent 按 SKILL.md 执行，产出 glossary.csv / bilingual.md）

# 3) 机器审计：段落 / 数字 / 占位符 / 单位 / 否定 / 术语
python scripts/check_translation.py \
  --source work/corpus/paper/source.txt \
  --translation work/corpus/paper/bilingual.md \
  --glossary work/corpus/paper/glossary.csv \
  --report work/corpus/paper/qa_check.md \
  --json work/corpus/paper/qa_check.json
```

`check_translation.py` 只用标准库；`prepare_document.py` 仅在处理 PDF 时需要 PyMuPDF，TXT/MD/DOCX 不需要。

### 退出码

- `0`：PASS 或仅 WARN
- `1`：FAIL（段落/数字/占位符/术语禁用变体等硬性项未通过）
- `2`：输入错误

---

## 目录结构

```text
term-lock-translator/
├── SKILL.md                  # 核心说明书（Agent 执行入口）
├── README.md
├── requirements.txt
├── scripts/
│   ├── prepare_document.py   # PDF/DOCX/TXT/MD → P0001 段落
│   └── check_translation.py  # 段落/数字/占位符/单位/否定/术语审计
├── tests/
│   └── test_check_translation.py   # 10 个回归测试
├── examples/
│   └── real-papers/
│       ├── sciimmunol/
│       ├── science/
│       └── scirobotics/
├── deliverables/
│   ├── GAIN_Report.docx / .pdf
│   └── Bilingual_Sample.docx / .pdf
└── docs/
    ├── data/                   # summary.json / term_analysis_v2.json
    └── archive/short-abstract/ # 早期 54 词实验
```

---

## 自检清单（C1–C10）

| 编号 | 检查项 | 判定 |
|---|---|---|
| C1 | 段落对齐 | 源段数 vs 译段数、编号连续性 |
| C2 | 数字保留 | 逐段多重集；缺失与新增都 FAIL |
| C3 | 单位保留 | `%`、`°C`、`pH` 等；辅助 WARN |
| C4 | 公式 | 占位符/公式串核对 |
| C5 | 否定与情态 | 否定丢失 WARN，转人工 |
| C6 | 术语一致性 | 命中禁用变体 FAIL |
| C7 | 结构 | 标题、列表、表格、图表编号 |
| C8 | 占位符残留 | 有残留即 FAIL |
| C9 | 长度异常 | 译/源字符比异常提示漏译/扩写 |
| C10 | 专名与参考文献 | 不译、不改写 |

交付门槛：**C1、C2、C4、C8 任一 FAIL ⇒ 禁止交付**；其余 WARN 必须进入人工确认清单。

---

## 故障注入：检查器不是只会说 PASS

| 注入事故 | 检查器反应 |
|---|---|
| 删掉一段（源 3 段 / 译 2 段） | C1 FAIL |
| 删掉 `85%` | C2 FAIL + C3 WARN |
| `1,024` 写成未还原占位符 | C8 FAIL + C2 FAIL |
| “未表现出”改成“表现出” | C5 WARN（转人工） |

4/4 检出。详见 `docs/archive/short-abstract/ab-test/fault_injection/`。

---

## 测试

```bash
python -m unittest discover -s tests -v
# Ran 10 tests ... OK
```

覆盖：干净译文通过、漏段、编号跳号、丢数字、数字格式等价、占位符残留、否定丢失、单位丢失、术语禁用变体。

---

## 边界与不做的事

- **不猜公式**：PDF 中表格/公式为图片或乱码时，保留 `[图片公式/表格，需人工处理]`，宁缺毋滥。
- **不合并/拆分段落**：编号是交付契约的一部分。
- **不静默处理歧义**：`H-NUM / H-TERM / H-AMB / H-SRC / H-STRUCT` 五类标记，必须进人工确认清单。
- **不把“润色/改写/缩写”混进翻译**：超出范围，另开任务。

---

## 局限

- 本次 A/B 只测“摘要 + 引言”，不是整篇 18 页论文；长文跨章节漂移尚未量化。
- 每篇基线 2 次、Skill 1 次；Skill 的 100% 由术语表“设计保证”，不是多轮统计结果。
- 术语同形率把可接受同义译法也算不同；真实评审应补充“可接受变体”白名单。
- 中文译文尚未经过领域作者盲审。

下一步建议：5 篇整论文 × 3 次运行 × 3 名盲评，报告术语一致率、数字召回、否定保留、段落完整率与审稿耗时。

---

## License

MIT © 2026 term-lock-translator contributors
