# 陪孩子解一道初中数学题

把孩子的题目和草稿交给 Codex 或 DeepSeek Harness。你会拿到一张辅导卡，知道孩子卡在哪一行、接下来可以怎样问，以及做完后怎么核对。

1. 用 Codex 或 DeepSeek Harness 打开整个 `junior-math-parent-coach` 文件夹，新建对话。
2. 在 Codex 输入 `$parent-junior-math`。使用 DeepSeek Harness 时可输入 `/parent-junior-math`。找不到技能时，请助手读取项目里的 [家长辅导技能](dsh-plugin/SKILL.md)。
3. 发题目和孩子已经写的几行，说明年级、学到哪节和哪些方法还没学。照片可以先遮住姓名和学校。
4. 每次问一句，等孩子写。只把「给孩子做」那一块发给孩子，最后一块留给自己核对。

可复制这段话，再换成你家的题目。

> 孩子七年级上册，学到解一元一次方程。这是题目和他写的两行草稿。请帮我看看从哪一行开始出问题，并给我一句可以先问他的话。

也可以直接翻 [按课本找题](core/课本章节与真题.md)、[中考练习](core/资料库/初中数学题库/入口.md) 和 [家长辅导示例](core/验收样例/学生可读性/总览.md)。想多做一题，可以看[中考首练与换题复测](core/data/paired_geometry/入口.md)。纸质书和孩子实际学过的内容决定用哪种解法。

维护和验收命令见[项目规格书](SPEC.md)。用 DeepSeek Harness 检查辅导流程时，可复制[家长对话实测剧本](HARNESS_TEST_PROMPTS.md)。DeepSeek Harness 可在项目根识别随仓库提供的技能。[DeepSeek Harness 技能发现](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md)
