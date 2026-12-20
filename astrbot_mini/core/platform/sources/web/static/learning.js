// 【第三次调整】新增文件：集中维护四个学习实验，以及过滤器与钩子的中文名称。
// 示例数据统一供实验卡片和会话快捷入口使用，避免两处命令各自维护。
export const lessons = [
  {
    id: "commands",
    plugin: "commands_lab",
    title: "参数与指令组",
    label: "01 · 命令",
    description: "同一个处理器接收类型化参数，父指令组和子命令都可以有别名。",
    commands: ["/lab greet 小明 2", "/实验 问候 小红"],
    expected: "先收到两条给小明的问候，再收到一条给小红的问候。把 2 改成 wrong，可以观察参数错误。",
    source: "commands_lab/main.py",
    usesModel: false,
  },
  {
    id: "filters",
    plugin: "events_lab",
    title: "过滤与执行顺序",
    label: "02 · 事件",
    description: "私聊、正则和自定义条件共同匹配；高优先级处理器先标注事件。",
    commands: ["observe: 测试消息"],
    expected: "收到「先标注再回复」，随后停止传播。时间线显示已停止传播，已发送的回复仍会保留。",
    source: "events_lab/main.py",
    usesModel: false,
  },
  {
    id: "hooks",
    plugin: "llm_lab",
    title: "模型请求与钩子",
    label: "03 · 生命周期",
    description: "产出模型请求后，命令暂停；响应经过钩子与发送阶段，再回到命令。",
    commands: ["/study 插件如何运行"],
    expected: "依次看到准备提示、带学习前缀的模型回复、命令恢复后的字符数。具体钩子调用可对照终端日志。",
    source: "llm_lab/main.py",
    usesModel: true,
  },
  {
    id: "tools",
    plugin: "llm_lab",
    title: "模型调用插件工具",
    label: "04 · 工具",
    description: "用 @llm_tool 声明工具，模型提供参数，框架注入当前消息事件。",
    commands: ["/tool_demo 小明"],
    expected: "使用 DeepSeek 观察模型是否请求调用 greet_user。工具执行后会返回当前会话标识。Mock 会复述提示词。",
    source: "llm_lab/main.py",
    usesModel: true,
  },
];

export const filterLabels = {
  CommandFilter: "命令匹配",
  EventMessageTypeFilter: "消息类别",
  PermissionTypeFilter: "权限检查",
  RegexFilter: "正则匹配",
};

export const hookLabels = {
  OnAstrBotLoadedEvent: "on_astrbot_loaded · 框架加载完成",
  OnLLMRequestEvent: "on_llm_request · 请求模型前",
  OnLLMResponseEvent: "on_llm_response · 模型响应后",
  OnDecoratingResultEvent: "on_decorating_result · 装饰结果",
  OnAfterMessageSentEvent: "after_message_sent · 成功发送后",
};
