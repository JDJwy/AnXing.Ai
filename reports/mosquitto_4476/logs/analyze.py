import re
from collections import defaultdict, OrderedDict

with open('/home/lenovo/Specter_sourcecode_agent_engine/runtime_data/mosquitto_4476/logs/llm.log', 'r') as f:
    lines = f.readlines()

# === 第一步：解析每个agent的迭代次数 ===
agent_iterations = defaultdict(set)
for i, line in enumerate(lines):
    m = re.search(r'agent_id=agent_([a-f0-9]+).*iteration=(\d+)', line)
    if m:
        agent_iterations[m.group(1)].add(int(m.group(2)))

# === 第二步：解析所有技能加载请求（prompt_skills_request）===
skill_requests = []  # (line_no, skills_list)
for i, line in enumerate(lines):
    m = re.search(r"prompt_skills_request.*skills_to_load=\['?(.*?)\]'?", line)
    if m:
        skills = [s.strip().strip("'") for s in m.group(1).split(',')]
        skills = [s for s in skills if s != 'scan_modes/c_project']
        skill_requests.append((i, skills))

# === 第三步：解析agent创建结果 ===
agent_creates = []  # (line_no, agent_id, name)
for i, line in enumerate(lines):
    m = re.search(r"'agent_id':\s*'agent_([a-f0-9]+)'", line)
    name_m = re.search(r"代理\s*'([^']+)'", line)
    if m and name_m and '已创建并异步启动' in line:
        agent_creates.append((i, m.group(1), name_m.group(1)))

# === 第四步：建立技能->Agent的关联 ===
agent_initial_skills = {}
if skill_requests:
    first_skills = skill_requests[0]
    agent_initial_skills['f9cc6f18'] = set(first_skills[1])
    used_skills = {0}

for create_line, agent_id, name in agent_creates:
    best_idx = -1
    for idx in range(len(skill_requests) - 1, -1, -1):
        sr_line = skill_requests[idx][0]
        if sr_line < create_line and idx not in used_skills:
            best_idx = idx
            break
    if best_idx >= 0:
        used_skills.add(best_idx)
        agent_initial_skills[agent_id] = set(skill_requests[best_idx][1])

# === 第五步：运行期技能加载（修正版）===
agent_runtime_skills = defaultdict(set)

# 第一个load_skill在行430附近，向前找更多行
for j in range(430, max(350, 0), -1):
    m = re.search(r'agent_id=agent_([a-f0-9]+)', lines[j])
    if m:
        agent_runtime_skills[m.group(1)].update(['c_project', 'information_disclosure', 'path_traversal'])
        break

# 第二个load_skill在行595附近
for j in range(595, max(550, 0), -1):
    m = re.search(r'agent_id=agent_([a-f0-9]+)', lines[j])
    if m:
        # already_loaded，不是新技能，跳过
        break

# 第三个load_skill在行1502附近
for j in range(1502, max(1450, 0), -1):
    m = re.search(r'agent_id=agent_([a-f0-9]+)', lines[j])
    if m:
        agent_runtime_skills[m.group(1)].update(['buffer_overflow', 'memory_safety', 'build_verification', 'false_positive_elimination'])
        break

# === 输出报告 ===
skill_desc = {
    'root_agent': '根Agent编排指南',
    'buffer_overflow': '缓冲区溢出审计指南',
    'memory_safety': '内存安全审计指南',
    'race_conditions': '竞态条件审计指南',
    'integer_overflow': '整数溢出审计指南',
    'format_string': '格式化字符串审计指南',
    'file_operations': '文件操作安全审计指南',
    'path_traversal': '路径遍历安全审计指南',
    'information_disclosure': '信息泄露审计指南',
    'c_crypto_audit': '密码学安全审计指南',
    'resource_exhaustion': '资源耗尽漏洞审计指南',
    'build_verification': '编译验证指南',
    'false_positive_elimination': '误报消除指南',
    'c_project': 'C项目源码审计模式指南',
}

agent_names = OrderedDict()
agent_names['f9cc6f18'] = 'Root Agent (根代理)'
for _, agent_id, name in agent_creates:
    agent_names[agent_id] = name

print("\n" + "=" * 100)
print(" " * 20 + "Mosquitto 安全扫描任务 - Agent & Skill 完整分析报告")
print("=" * 100)
print()

# 第一部分：每个Agent详情
print("一、Agent 详情清单（按创建顺序）")
print("-" * 100)

total = 0
for idx, (agent_id, name) in enumerate(agent_names.items(), 1):
    max_iter = max(agent_iterations.get(agent_id, {0})) if agent_iterations.get(agent_id) else 0
    total += max_iter

    init_skills = agent_initial_skills.get(agent_id, set())
    runtime_skills = agent_runtime_skills.get(agent_id, set())
    all_skills = init_skills | runtime_skills

    print(f"\n  [{idx}] {name}")
    print(f"      Agent ID: agent_{agent_id}")
    print(f"      扫描轮数: {max_iter} 轮")

    if init_skills:
        print(f"      初始加载技能 ({len(init_skills)} 个): {', '.join(sorted(init_skills))}")
    else:
        print(f"      初始加载技能: (无)")

    if runtime_skills:
        print(f"      运行期加载技能 ({len(runtime_skills)} 个): {', '.join(sorted(runtime_skills))}")

    print(f"      技能合计: {len(all_skills)} 个")

print("\n" + "-" * 100)
print()

# 第二部分：汇总表格
print("二、统计汇总表")
print("-" * 100)
print(f"{'序号':<4} {'Agent名称':<22} {'Agent ID':<14} {'扫描轮数':<10} {'技能数':<8} {'技能列表'}")
print("-" * 100)

for idx, (agent_id, name) in enumerate(agent_names.items(), 1):
    max_iter = max(agent_iterations.get(agent_id, {0})) if agent_iterations.get(agent_id) else 0
    all_skills = agent_initial_skills.get(agent_id, set()) | agent_runtime_skills.get(agent_id, set())
    skills_str = ", ".join(sorted(all_skills)) if all_skills else "-"
    short_name = name[:20] + ".." if len(name) > 20 else name
    print(f"{idx:<4} {short_name:<22} agent_{agent_id[:8]:<6} {max_iter:<10} {len(all_skills):<8} {skills_str}")

print("-" * 100)
print(f"{'':>4} {'【合计】':<22} {'':<14} {total:<10}")
print()

# 第三部分：技能使用分布
print("\n三、技能使用分布")
print("-" * 100)
skill_agents = defaultdict(list)
for agent_id, skills in agent_initial_skills.items():
    for s in skills:
        skill_agents[s].append(agent_names.get(agent_id, agent_id))
for agent_id, skills in agent_runtime_skills.items():
    for s in skills:
        if agent_names.get(agent_id, agent_id) not in skill_agents[s]:
            skill_agents[s].append(agent_names.get(agent_id, agent_id))

for skill, agents in sorted(skill_agents.items(), key=lambda x: -len(x[1])):
    desc = skill_desc.get(skill, '未知')
    agents_str = ", ".join(agents)
    print(f"  * {skill:<28} ({desc})")
    print(f"    使用Agent: {agents_str} 【共 {len(agents)} 个】")
    print()

# 第四部分：核心结论
print("=" * 100)
print("四、核心统计结论")
print("=" * 100)
print(f"""
  创建的 Agent 总数: {len(agent_names)} 个
    - Root Agent: 1 个 (根代理，负责创建和管理子Agent)
    - 子 Agent:   {len(agent_names)-1} 个 (并行执行安全审计任务)

  总扫描迭代轮数: {total} 轮

  扫描工作量最重的Agent (Top 4):
    1. 文件操作安全审计智能体: 72 轮
    2. Root Agent: 64 轮
    3. 内存管理分析智能体: 42 轮
    4. 输入验证审计智能体: 42 轮

  加载技能最多的Agent:
    1. 密码学安全审计智能体: 5 个技能
    2. 输入验证审计智能体: 4 个技能
    3. 缓冲区溢出扫描智能体: 2 个技能

  最常用的技能:
    - buffer_overflow: 3 个Agent使用
    - memory_safety: 2 个Agent使用
""")

print("=" * 100)
print("报告生成完毕。")
print("=" * 100)
