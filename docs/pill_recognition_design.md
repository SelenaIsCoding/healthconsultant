# 药片与包装识别设计

2026-12-15 · 设计提案，尚未训练或接入。参见[实施顺序](pill_recognition_iteration_plan.md)、[授权与数据流](privacy_design.md)、[模型实验](post_training_experiments.md)。工作区基线 e8f0cf9，含并行修改。

## 用户拿来一片药时

入口沿用「用药指导」。允许上传单面、正反面两张图、胶囊、铝塑板或外盒。用户明确选择「识别药品」时保留该意图。纯图片且用途不明时，本地分类置信不足就问「想识别药品，还是解读报告？」。多枚混在同一张图时首版请用户选中一枚或重拍。禁止把不同药片的两个面拼成一个样本。

结果有三种。能可靠读出特征且在目标市场库中有可区分的匹配时，展示最多三个外观相似候选、获准展示的参考图、相同点、冲突项和来源。缺关键视角时一次只请求最有用的一项，例如背面刻印。库外、无区分度、互相矛盾或补拍仍模糊时，说明无法可靠识别，建议携原包装请药师核实。不给未确认的药片提供服用、换药或剂量建议。出现疑似误服等紧急风险时先走已有风险升级路径，不等补拍。参见 [Poison Control 关于药片刻印与药师核对的说明](https://www.poison.org/articles/generic-drugs-versus-brand-name-drugs)。

**输出示例**　「照片中能看到一条刻痕，另一面的字符还看不清。仅凭这一面无法可靠区分，请补拍同一片药的背面。核实前请勿凭图片服用。」图片候选只表示外观近似，不表示药物成分、疗效相同或可以互换。

## 公开数据优先

2026-12-15 检索了 NLM、GitHub、Mendeley Data、Hugging Face 和国内药学论文。以下核对到发布页和作者声明，尚未下载压缩包、核查逐图标签或取得部署授权。

| 数据源 | 可复用部分 | 使用边界 |
| --- | --- | --- |
| [ePillID 官方说明](https://github.com/usuyama/ePillID-benchmark)及[发布页](https://github.com/usuyama/ePillID-benchmark/releases) | 作者给出约 1.3 万图、4,902 种药片、9,804 个正反面外观类别。适合小样本检索、手机图对参考图的研究基线 | 作者明确仅供研究。不能依据代码 MIT 标记推断图像可部署。研究索引和派生模型与产品分开 |
| [NLM C3PI 归档](https://datadiscovery.nlm.nih.gov/Chemicals-and-Drugs/Computational-Photography-Project-for-Pill-Identif/5jdf-gdqh) | 美国参考图来源线索，可核对来源和类别 | 逐批核对归档可用性及[使用条件](https://www.nlm.nih.gov/databases/download.html)。与 ePillID 做来源和图像去重，不直接当独立测试集 |
| [Mobile-Captured Drug Packs v2](https://data.mendeley.com/datasets/bsmy5jjysy/2) | 2,000 张手机包装照片，页面标注 CC BY 4.0。适合包装质量、光照和 OCR 流程研究 | 仅包装图。遵守署名和变更说明，另核对文字标注、中文覆盖和第三方权利 |
| [国内医院裸片图片库实践](https://www.chinahlyy.com/CN/10.3969/j.issn.2096-3327.2023.02.014) | 提供国产品种采集与查询思路 | 本次未核实公开下载及再利用授权，不能把论文当作可导入图库 |

**何时自建**　先定义大陆试点目录，按批准文号、厂家、规格、剂型和外观版本列出目标条目。对每个来源登记可下载性、地区、用途授权、再展示权、标签可靠性、双面图、实拍查询图和市场映射。已有合格条目直接复用。缺少授权时先申请合作，仍缺时才定向采集。当前没有核实到同时满足上述条件的完整大陆公开库，这个结论不等于不存在可用子集。

若确需补采，建议先选 20–50 个缺失或易混淆的产品做可行性试点。采用获授权的供应方、药房或项目专门采集的样品，不从用户咨询图库取图。每项留包装与产品记录的对应依据、双面参考图、不同设备及光线下的独立查询图，记录批次与采集会话。双人核对，争议条目隔离。照片不含患者标签和定位信息。未具备对应市场数据前，线上只展示可观测特征与补充要求。

## 系统边界与执行顺序

[现有识别器](../backend/skills/medicine_clip.py)按图片与包装文字的余弦相似度排序，保留作包装基线。[消息入口](../backend/api/routes.py)通过 [safe_files](../backend/health/service.py)投影报告指标，[任务规划](../backend/workflow/nodes.py)对非空附件安排读报告。简单把原图放回 attachments 会混淆报告、药片和云端权限。

1. 通过隐私层把附件分成报告投影、仅本地药品句柄和待澄清项。句柄绑定用户、会话、文件版本、用途、有效期和授权版本。图状态不给模型暴露存储地址。设置合成正文「识别所选药品」前提是用户已显式选中该操作。
2. 新工具 **pill_recognition** 仅在本地解析对应句柄。先检查质量和类型。药盒及铝塑板走方向校正、OCR、批准文号与厂家字段提取。药片或胶囊走裁剪、形状、分色、刻痕和刻印识别。保留无法辨认字符的未知位置，不自动补字。
3. 用冻结视觉编码器和精确余弦检索建立可解释基线。对比 DINOv2 与当前 CLIP 的图像向量，首轮无需训练检测器。独立召回图像近邻及刻印匹配，按地区过滤后融合排名。按产品聚合双面组合，校验可能的正反互换。高可信刻印冲突直接排除。无比例尺不估算毫米尺寸。
4. 在独立校准集上确定质量、近邻距离与候选差距阈值，分别评估无刻印、同形异药、不同批次及库外样本。没有通过校准的类别不报药名。参考[图像与刻印联合检索研究](https://pubmed.ncbi.nlm.nih.gov/36637893/)。
5. 主图先收集视觉观察，再执行必要的 [medicine_reader](../backend/skills/medicine_reader.py)。保留原始用户输入作为强制检查依据。只允许独立提取且用户核对的包装字段或明确输入查询权威记录。禁止将视觉候选名称回填成用户确认。药品身份不明时走现有未确认分支，允许展示安全的候选或补拍提示。包装记录匹配也不能证明散落药片来自该包装。

## 合同与索引

新增视觉输出样例，所有字段由服务端约束。候选使用 catalog_id、外观版本、匹配特征、冲突项和来源 ID，界面按授权范围解析。浮点相似度只供内部评测。

```json
{
  "kind": "loose_tablet",
  "visual_status": "needs_view",
  "identity_status": "unconfirmed",
  "features": {"shape": "round", "imprint": null},
  "candidates": [],
  "requested_view": "reverse",
  "catalog_version": "demo-v1"
}
```

visual_status 枚举为 candidates、needs_view、unknown、unavailable。视觉工具的 identity_status 固定为 unconfirmed。权威记录核验另记 registry_status，不能共享成功标志。强制流程在待补拍时只允许追问，不能因视觉工具成功而结束核验。用户拒绝补充或两次补拍无效时停止相同追问。

参考目录按产品、外观版本和图片三级组织。记录 market、approval_no、manufacturer、strength、dosage_form、side、capture_group、source、license_scope、sha256、encoder_revision 和 index_version。独立命名空间保存视觉向量，禁止混入医学文本索引和私人附件。索引构建先验清单再原子切换。来源撤回时先禁止召回及展示，再重建索引并清理缓存。
