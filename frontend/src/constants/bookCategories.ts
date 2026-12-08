/** Canonical book categories — keep in sync with TOPC bookCategories.ts */

export const BOOK_CATEGORIES = [
  '编程语言',
  '数据结构',
  '操作系统',
  '计算机网络',
  '数据库',
  '系统架构',
  '嵌入式',
  '机器学习',
  '计算机视觉',
  '机器人',
  '开发工具',
  '金融投资',
  '数学',
  '考研政治',
  '个人成长',
  '参考资料',
] as const

export type BookCategory = (typeof BOOK_CATEGORIES)[number]

type Rule = { category: BookCategory; patterns: RegExp[] }

const RULES: Rule[] = [
  { category: '考研政治', patterns: [/考研政治/, /政治一页纸/, /马原|毛中特|思修|近代史纲要/] },
  { category: '数学', patterns: [/线代/, /线性代数/, /高等数学/, /概率论/, /微积分/] },
  {
    category: '金融投资',
    patterns: [/投资分析/, /组合管理/, /证券|基金|理财/, /操盘/, /均线/, /龙虎榜/, /小岛经济学/, /经济学/],
  },
  {
    category: '机器学习',
    patterns: [/机器学习/, /深度学习/, /神经网络/, /Machine\s*Learning/i],
  },
  {
    category: '计算机视觉',
    patterns: [/计算机视觉/, /Computer\s*Vision/i, /CVAA|Szeliski/i, /图像处理|OpenCV/i],
  },
  {
    category: '机器人',
    patterns: [/Robotics/i, /机器人/, /机械臂/],
  },
  {
    category: '嵌入式',
    patterns: [/嵌入式/, /Embedded/i, /单片机|STM32|RTOS/i],
  },
  {
    category: '计算机网络',
    patterns: [/计算机网络/, /TCP/, /IP\s*网络/, /套接字|Socket/i, /HTTP/, /网络编程/, /通信协议/],
  },
  {
    category: '操作系统',
    patterns: [/深入理解计算机系统/, /操作系统/, /CSAPP/i, /Linux.*(内核|系统)/i],
  },
  {
    category: '数据结构',
    patterns: [/数据结构/, /算法导论/, /Algorithms/i],
  },
  {
    category: '数据库',
    patterns: [/MySQL|PostgreSQL|MongoDB|Redis/i, /数据库/, /SQL/],
  },
  {
    category: '系统架构',
    patterns: [/系统架构/, /Nacos/, /微服务/, /分布式/, /传统软件开发/, /FDE|前线部署/],
  },
  {
    category: '开发工具',
    patterns: [/Git/i, /Docker|Kubernetes|K8s/i],
  },
  {
    category: '个人成长',
    patterns: [/认知觉醒/, /自我改变/, /习惯|心态|成长/],
  },
  {
    category: '参考资料',
    patterns: [/国民经济行业分类/, /国家标准|行业分类/],
  },
  {
    category: '编程语言',
    patterns: [
      /C\+\+|Java|Python|Go语言|Rust|TypeScript|JavaScript|Qt/i,
      /程序设计语言/,
      /七周七语言/,
      /Primer/,
      /设计模式/,
    ],
  },
]

export function inferBookCategory(title: string | null | undefined): string {
  const t = (title || '').trim()
  if (!t) return ''
  for (const rule of RULES) {
    if (rule.patterns.some((re) => re.test(t))) return rule.category
  }
  return ''
}
