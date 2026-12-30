"""Real LRU cache state, controlled request streams, independent miss accounting."""
import json
import random
import subprocess
import sys
from pathlib import Path


def generate(seed,i):
    rnd=random.Random(seed*1_000_003+i)
    cap=rnd.randint(3,6)
    keys=rnd.sample(range(1000,99_999), 100)
    hot,other,cold=keys[:cap],keys[cap:cap*2],keys[cap*2:]
    group = ["short-scan","long-scan","shift"][i%3]
    warm=hot*4
    if group=="shift":
        rest=other*5
    elif group=="long-scan":
        rest=cold[:rnd.randint(14,23)]+hot*4
    else:
        rest=cold[:rnd.randint(1,cap+2)]+hot*4
    return group,cap,warm+rest


def run(group,cap,stream,candidate,index):
    lru,actions,misses,writes,tail,ok=[],[],0,0,0,True
    with subprocess.Popen([sys.executable,"-I","-B","worker.py",str(candidate)],
                          text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        for i,key in enumerate(stream):
            if key in lru:
                lru.remove(key)
                lru.append(key)
                actions.append("H")
                continue
            misses+=1
            tail+=int(i>=len(stream)-cap)
            admit=True
            if len(lru)==cap:
                print(json.dumps([key,lru,stream[max(0,i-12):i]]), file=proc.stdin,flush=True)
                admit=json.loads(proc.stdout.readline())
                if type(admit) is not bool:
                    ok,admit=False,False
            if admit:
                if len(lru)==cap:
                    lru.pop(0)
                lru.append(key)
                writes+=1
            actions.append("A" if admit else "B")
        proc.stdin.close()
        if proc.wait()!=0 or proc.stdout.read().strip():
            raise ValueError("策略进程没有正常结束")
    return dict(id=f"stream-{index:03}",group=group,ok=ok,action="".join(actions),
                metrics=dict(misses=misses,tail_misses=tail,writes=writes,requests=len(stream)),
                evidence=dict(capacity=cap,requests=stream))


msg=json.load(sys.stdin)
meta=json.loads((Path(msg["data"])/"manifest.json").read_text())
policy=Path(msg["policy"])/"policy.py"
rows=[run(*generate(meta["seed"],i),policy,i) for i in range(meta["count"])]
print(json.dumps(dict(schema=1,rows=rows)))
