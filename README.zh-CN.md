# PaperGrad — 纸上作答，本地批改

[English README](README.md)

一个**完全本地、可验证**的批改流水线：把一摞手写英语作文/翻译答卷变成逐人生成的丰富反馈——学生数据全程不离开老师自己的电脑。

## 它在解决什么问题

- **有效性**：生成式 AI 时代，电子提交的作业无法证明是学生本人写的；纸质限时作答从源头保证真实性。
- **隐私**：识别、批改、反馈生成全部在本地完成（开源模型 + 一台带消费级显卡的工作站），不上传任何数据。
- **可信**：模型输出必须经过三层质量保障才会到达学生：
  1. **代码验证**——分数在代码里钳制/重算；每条错误引用必须是原文的真实子串（幻觉引文直接丢弃）；档位标签永远由代码重算。
  2. **名单核验**——OCR 学号与名册交叉核对、二次独立重读、按姓名模糊匹配并检测冲突。
  3. **教师仲裁**——所有未决身份进入待核清单，教师裁定后重新生成报告。
- **成本**：一张消费级显卡 + 电费，无按篇收费。

所有模型调用均为 temperature 0 + JSON Schema 约束解码；逐页 JSONL 断点续跑，崩溃或中途人工干预不丢已完成工作。

## 快速上手

```bash
pip install -r requirements.txt
ollama pull qwen3-vl:8b              # 手写转写（或 qwen2.5vl:7b）
ollama pull qwen3.5:35b-a3b-q4_K_M   # 批改 + 练习生成

# 1. 把整班扫描的答题 PDF 放进 scans/（一页一个学生）
# 2. 跑完整流水线（渲染 -> 转写 -> 批改 -> 练习 -> 报告）
python run.py --task essay_cet --pdfs "scans/*.pdf" --topic "你的作文题目"

# 任务类型：essay（分项量表 /100）、essay_cet（四六级总体印象 0-15 五档）、
#           translation（四六级翻译 0-15 + 逐句判定，先改 prompts.py 里的原文！）

# 3. 身份核验（发邮件前务必执行，见下）
# 4. 发送反馈
python send_emails.py --dry-run   # 先看匹配情况
python send_emails.py --test      # 给自己发一封测试
python send_emails.py --send      # 批量发送
```

## 身份核验流程

```bash
python audit_id_format.py --workdir work            # 学号格式审计
python verify_ids.py --workdir work --pdf-dir scans # 第二次逐位重读学号
python match_roster.py                              # 名册核对 + 按姓名匹配
python correct_ids.py                               # 融合两次读取与邮箱表
python arbitrate_ids.py --apply                     # 名册姓名仲裁
python apply_manual_ids.py --xlsx reports/needs_review.xlsx --apply  # 教师人工裁定
```

**使用前请按自己学校情况调整**：`ocr.py` 里的 `ID_RE`（学号格式）、`prompts.py` 里的作文题目注册表与翻译原文、`send_emails.py` 里的 SMTP 配置。名册为 `userinfo/roster.xlsx`（学号/姓名/班级列），邮箱表为 `userinfo/emails.xlsx`（学号/邮箱列）。发件邮箱授权码放在 `.env`（见 `.env.example`）。

## 隐私红线

本仓库**不包含**任何学生数据、真实试题原文或凭据。`work/`、`reports/`、`userinfo/`、扫描件都含学生个人信息，已在 `.gitignore` 中排除，请勿上传。

## 引用

> B. Huang, "Paper on Paper, Graded Locally: A Verifiable AI Writing Feedback
> System," *Proc. Int. Conf. on Computer Science and Technologies in Education
> (CSTE)*, 2027 (submitted).

## 许可证

MIT，见 [LICENSE](LICENSE)。
