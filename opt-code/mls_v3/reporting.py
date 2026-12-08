"""Generate an honest partial or final report from hash-checked checkpoints."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
from legacy import conservative, samples, sha256, submission_hashes, tns_noise


def load(path):return json.loads(Path(path).read_text())


def report(work):
    work=Path(work);r=load(work/'study.json');rows=[];details=[];history=load(work/'history.json') if (work/'history.json').exists() else {}
    for case in r['case_order']:
        bp=work/'cases'/case/'baseline/search.json'
        if bp.exists():
            b=load(bp);base=b['states'][b['baseline']]
            if samples(base):rows.append(dict(case=case,arm='baseline',**conservative(samples(base)),gain_ns=0,
                     repeats=len(samples(base)),noise_ns=tns_noise(samples(base)),new_candidates=0,status='measured'))
        for item in r['experiment_matrix']:
            if item['case']!=case:continue
            p=work/'cases'/case/item['arm']/'search.json'
            if not p.exists():continue
            s=load(p);states=s['states'];baseline=states[s['baseline']];winner=states.get(s.get('winner'))
            counts=Counter(st['status'] for st in states.values() if st['id'] in s['new_candidates'])
            rankings=[load(x) for x in (p.parent/'rankings').glob('*.json')]
            d=dict(case=case,arm=item['arm'],status=s['status'],budget=item['budget'],
                attempted=len(s['new_candidates']),official=sum(bool(samples(states[k])) for k in s['new_candidates']),
                failures=counts['failed'],failure_rate=counts['failed']/max(1,len(s['new_candidates'])),
                productive_nets=[q['productive_nets'] for q in rankings],
                scanned_nets=[q['scanned_nets'] for q in rankings],
                coverage=[q['coverage'] for q in rankings],
                rejection_reasons=dict(Counter(reason for k in s['new_candidates'] for reason in states[k].get('baseline_assessment',{}).get('reasons',[]))),
                grt_seconds=sum(states[k].get('grt_runtime_seconds',0) for k in s['new_candidates']),
                official_seconds=sum(run.get('runtime_seconds',0) for st in states.values() for run in st.get('official_runs',[]) if not run.get('cache_hit')),
                planner_seconds=sum(q.get('runtime_seconds',0) for q in rankings),
                stage_wall_seconds=max(0,s.get('finished_unix',datetime.now().timestamp())-s['created_unix']),
                stop_reason=s.get('stop_reason'),code_epochs=s.get('code_epochs'),
                verified_winner=bool(winner and (not winner['operations'] or winner.get('final_repeats',0)>=2)))
            details.append(d)
            if winner:
                metrics=conservative(samples(winner));baseline_best=max(m['tns_ns'] for m in samples(baseline))
                if submission_hashes(s['published'])!=winner['artifacts']:raise ValueError('Published report artifact hash differs')
                rows.append(dict(case=case,arm=item['arm'],**metrics,gain_ns=metrics['tns_ns']-baseline_best,
                       repeats=len(samples(winner)),noise_ns=tns_noise(samples(winner)),new_candidates=len(s['new_candidates']),
                       status=s['status'],published=s['published'],winner=winner['id'],modified_nets=[p['net'] for p in winner['operations']],
                       verified=d['verified_winner']))
    text=['# MLS v3 实验报告', '',f"更新时间：{datetime.now().astimezone().isoformat(timespec='seconds')}。状态：**{r['status']}**；当前阶段：`{r['stage']}`。",'',
          '官方 evaluator 保持不变；GRT 8 线程，官方评估 32 线程、最多并发 2 个。候选按官方 TNS 排序，WNS、DRC、线长相对原始 baseline 的最好重复测量值保护。', '',
          '预算：bp_fe 覆盖对照 12、完整冷启动 12、历史热启动 40；其余七例各 12。失败重试不新增候选编号。所有非 baseline 最终方案需要额外两次独立测量。','',
          '| Case | 实验臂 | TNS ns | ΔTNS ns | WNS ns | DRC | 线长 μm | 重复数 | 新候选 | 状态 |',
          '|---|---|---:|---:|---:|---:|---:|---:|---:|---|']
    for x in rows:
        text.append(f"| {x['case']} | {x['arm']} | {x['tns_ns']:.2f} | {x['gain_ns']:+.2f} | {x['wns_ns']:.5f} | {x['drc']} | {x['drt_wirelength_um']:.2f} | {x['repeats']} | {x['new_candidates']} | {x['status']} |")
    text+=['','历史质量参照（bp_fe；不计入冷启动候选预算）：','',
           '| 参照 | TNS ns | WNS ns | DRC | 线长 μm |','|---|---:|---:|---:|---:|']
    for name,ss in history.get('controls',{}).items():
        if ss:
            m=conservative(ss);text.append(f"| {name} | {m['tns_ns']:.2f} | {m['wns_ns']:.5f} | {m['drc']} | {m['drt_wirelength_um']:.2f} |")
    text+=['','| Case / 臂 | 官方结果 / 新候选预算 | 失败率 | 产出网数 | GRT / 官方 / 规划累计秒 | 阶段墙钟秒 |','|---|---:|---:|---|---|---:|']
    for d in details:
        text.append(f"| {d['case']}/{d['arm']} | {d['official']}/{d['budget']} | {d['failure_rate']:.1%} | {d['productive_nets']} | {d['grt_seconds']:.1f} / {d['official_seconds']:.1f} / {d['planner_seconds']:.1f} | {d['stage_wall_seconds']:.1f} |")
    text+=['','官方耗时为调用墙钟累计值，含并发，历史种子与 baseline 的调用在多个实验臂内可能重复引用；不能将此列相加作为整轮墙钟。完整运行时间、覆盖、失败原因和代码变更见机器记录。','',
          f"已完成阶段 {len(r['stages'])}/{len(r['experiment_matrix'])}；整轮墙钟 {max(0,r.get('finished_unix',datetime.now().timestamp())-r['created_unix']):.1f} 秒。",'']
    upgraded=[x for x in rows if x['case']=='bp_fe' and x['arm'] in ('cold','warm') and x.get('verified') and x['tns_ns']>-8580.84]
    if upgraded:text.append('bp_fe 独立复评通过且超过 v2：'+', '.join(f"{x['arm']} ΔTNS(v2)={x['tns_ns']+8580.84:+.2f} ns" for x in upgraded)+'。')
    else:text.append('尚无独立复评通过的 bp_fe v3 版本收益提升结论。无改善的 case 发布已验证 baseline；所有负结果保留。')
    if r.get('error') and r['status']!='completed':text+=['',f"待处理错误：`{r['error']}`。失败阶段没有标为完成。"]
    text+=['',f"固定镜像：`{r['provenance']['bp_fe']['image_id']}`。",f"Checkpoint：`{work}`。",'']
    output=Path(r['root'])/'docs'/f"{r['label']}_report.md"
    temporary=output.with_suffix('.md.tmp');temporary.write_text('\n'.join(text));temporary.replace(output)
    from legacy import save
    save(work/'report.json',dict(status=r['status'],rows=rows,details=details,source_sha256=sha256(work/'study.json'),markdown=str(output),markdown_sha256=sha256(output)))
    return str(output)
