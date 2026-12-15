# Sealie SVG preprocessing v1.1.0

基于 v1.0.0 的独立实验工具，不修改原始 SVG、源 manifest 或现有 FontForge 构建器。仅依赖 Python 3.9+ 标准库。默认 RDP 容差 0.4，保留跨笔画完全同坐标的顶点、路径端点、已有显式 Z、路径顺序和原有坐标字符串。不拟合曲线、不展开描边。

## 安装及运行

复制 `tools/svg_preprocess.py` 到 sealienew 的 `tools/`。若要运行附带测试，复制 `tests/test_svg_preprocess.py` 和 `tests/fixtures/`（九个真实样本）。

```powershell
python tools/svg_preprocess.py --version
python -m unittest discover -s tests -p test_svg_preprocess.py -v
python tools/svg_preprocess.py --input svg --output build/svg-rdp04-closed --tolerance 0.4
```

输出目录必须不存在，脚本先暂存，成功才发布整个输出目录。输入和输出目录不得互相包含。`--limit 200` 按 codepoint 处理前 200 个，默认 0 表示全部。`--no-protect-shared` 仅供诊断。`--no-normalize-closed-paths` 恢复 v1.0.0 的隐式闭合处理，可用于单独比较闭合规范化；两者应使用不同输出目录。

## 闭合规范化

先运行与 v1.0.0 一致的 RDP，再对首尾完全相同、未使用 Z、具有至少三个不同且不共线顶点的路径，将最后一个重复起点的 L 替换为 Z。起点及最后一条几何边不变，其他路径、顺序、属性不变。不使用 RDP 容差判定闭合；近似闭合不自动连接。原始或简化后退化的环路、末尾仍有连续重复接缝点的路径保守跳过，记入统计；已显式闭合的路径不做额外规范化。该规则仅适用于严格校验的 seal-centerline-1 圆头、圆角、恒宽描边，不是任意 SVG 的通用规则。闭合状态改变可能影响 FontForge 的内部处理，SVG 几何边不变不等于字体输出已经通过验证。

## 输出和报告

输出 SVG 与以下文件同级：

- `manifest.json`：校验源 manifest（如存在）集合及所选字形哈希，复制上游 authoring 字段并更新输出 `svg_sha256`。authoring 哈希仍为上游来源；无源 manifest 时生成最小 manifest。
- `preprocess-report.json`：schema_version 2，新增 `closure_normalization`（启用状态、原显式闭合数、隐式闭合数、规范化数、影响字形数、退化跳过数、禁用数、输出显式闭合数、剩余隐式闭合数）。分别记录 RDP 删除点数和闭合规范化删除重复末点数。
- `preprocess-report.csv`：逐字形统计、RDP 后点数、规范化数、退化跳过数、哈希和耗时。
- `preprocess-paths.csv`：逐路径统计、`svg_closed`（输入）、`svg_closed_after`（输出）、`closure_status`、`closure_normalized`、`changed`、`points_after_rdp` 等。原 `status` 仍仅代表 RDP 阶段；`changed` 包括仅闭合规范化的路径。

`points_after` 是实际写出的 M/L 点数，不计 Z；`points_after_rdp` 是闭合规范化前的点数。`max_span_error` 是 RDP 对应跨度的最大顶点到替代线段距离（字体单位），不代表描边填充误差或拓扑证明。替换闭合边不额外增加该误差。

输入必须是 canonical `seal-centerline-1`，文件名 `U{codepoint:05X}.svg`。不支持任意 SVG、相对命令或隐式重复坐标命令；不支持的结构或源哈希错误终止。未改变 SVG 保留原始字节；修改时重新序列化 XML，保留其他路径属性和坐标数值。

## FontForge 验证

```powershell
fontforge -script svg_to_ttf.py build/svg-rdp04-closed you-rdp04-closed.ttf --limit 200
```

保持 `glyph.importOutlines(svg_path)` 默认设置，不加入全字形 `correctDirection()`、`removeOverlap()` 等实验性操作。无需重新运行未经预处理的 Original。注意 U+3D1BB 不在从 U+3D000 开始的前 200 个连续 codepoint 范围内；建议另取三个已知异常字形作回归测试。

```powershell
New-Item -ItemType Directory -Force build/closure-regression | Out-Null
foreach ($cp in @('U3D09F','U3D0E6','U3D1BB','U3D060')) {
    Copy-Item "build/svg-rdp04-closed/$cp.svg" build/closure-regression/
}
fontforge -script svg_to_ttf.py build/closure-regression closure-regression.ttf
fontforge -script svg_path_probe.py build/svg-rdp04-closed/U3D060.svg stroke-19 stroke-20 stroke-21
```

## 本次验证

20 项单元测试通过；9 个真实样本 144 条路径，2596 → 1667（RDP）→ 1658（闭合规范化），共 9 条隐式闭合规范化，涉及 6 个字形，无退化跳过，最大 RDP 跨度误差 0.3999290349。关闭规范化时，9 个样本的 SVG 输出字节和旧版逐路径统计字段完全一致。回归测试覆盖 U3D09F、U3D0E6、U3D1BB 和 U3D060，验证规范化后恢复隐式闭合表示所得坐标序列完全相同，未受影响 Path 属性不变。

本执行环境未安装 FontForge，也没有完整 11,328 个源 SVG。上述为预处理与结构回归测试，不是 TTF/OTF 的质量或性能复测。`sample-rdp04-closed/` 内为九个样本的真实输出和报告（报告的 full_input_processed 仅指这九个样本所在输入目录）。未提交 GitHub 或修改原仓库。
