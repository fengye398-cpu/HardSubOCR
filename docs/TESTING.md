# 测试与回归检查

## 基础语法检查

```powershell
python -m compileall src
```

仓库中的脚本只依赖 Python 标准库；没有第三方 Python 包需要安装。

## SRT 回归门禁

脚本：

```text
src/regression/srt_regression_check.py
```

它对比：

- 生成的 SRT 和参考 SRT；
- 漏条、额外条目；
- 字符正确率；
- 整条一致率；
- 分语言正确率；
- 时间轴平均误差与双向命中率；
- 关键保留文本；
- 审查报告的高/低置信度数量；
- 自动拆行修改条数。

公开仓库不包含测试视频、参考 SRT、用例配置和基线文件。这些材料需要使用自己的合法测试素材建立。

### 准备本地回归配置

把配置放在：

```text
src/regression/regression_srt_cases.json
```

该文件和基线文件：

```text
src/regression/regression_srt_baseline.json
```

都已经加入 `.gitignore`，不会被提交。

配置格式可以参考：

```json
{
  "version": 1,
  "baseline": "regression_srt_baseline.json",
  "method": "SRT reference",
  "tolerances": {
    "char_accuracy_drop": 0.05,
    "exact_rate_drop": 0.2,
    "timing_mae_increase": 0.005,
    "timing_hit_rate_drop": 0.5
  },
  "cases": [
    {
      "id": "S01",
      "name": "示例",
      "reference": "fixtures/reference.srt",
      "generated": "fixtures/generated.srt",
      "review": "fixtures/generated_review.txt",
      "autosplit": null,
      "autosplit_changes": null,
      "must_contain": [],
      "must_contain_autosplit": []
    }
  ]
}
```

路径按本机测试素材填写，可以指向仓库外。不要把受版权保护的测试视频或完整字幕提交到公开仓库。

### 运行

```powershell
python src\regression\srt_regression_check.py
```

只检查指定用例：

```powershell
python src\regression\srt_regression_check.py --case S01
```

指定其他配置：

```powershell
python src\regression\srt_regression_check.py --config .\local\cases.json
```

确认差异属于预期修改后，才显式更新基线：

```powershell
python src\regression\srt_regression_check.py --update-baseline
```

不加 `--update-baseline` 时，脚本只读检查，不修改 SRT、报告、自动拆行结果或基线。

## VideoSubFinder 配置选择记录

高召回配置和普通配置的完整 T01–T10 对比、门禁结果和最终选择见：

[VSF_CONFIG_SELECTION.md](VSF_CONFIG_SELECTION.md)

当前默认仍为：

```text
videosubfinder-cli-windows-x64\settings\general_high_recall.cfg
```

## 路径与模型预检测试

建议在发布前覆盖：

- ASCII 安装路径：模型预检成功；
- 中文安装路径：模型和图片使用相对路径，OCR 成功；
- 模型文件损坏或不存在：预检在提取前失败，并显示服务端日志；
- CrispEmbed 服务返回 HTTP 503：立即失败，不继续处理全部图片；
- 模型目录和图片目录跨盘符时，如果无法构造 ASCII 相对路径，应提前报错。

手动预检命令：

```powershell
python src\ocr\vsf_glm_ocr.py --check-model -o .\preflight.srt
```

## 语言/特殊用例

建议在本地测试中覆盖：

- 中文 + 日文；
- 中文 + 英文；
- 中文 + 韩文；
- 英文单语/中文单语；
- 三行字幕与单行字幕；
- 制作人员、版权、品牌、背景文字；
- 近似重复字幕；
- 自动拆行边界；
- 无 SRT 参考的不变量用例。

韩语当前只做低频兼容，不做韩语自动拆行。
