from attack_lab import run
from pathlib import Path
import sys
ids = ["pers142","pers150","pers153","pers138","pers33"]
loader = run.build_profiles
def select(*args,**kwargs):
    by_id = {p["profile_id"]:p for p in loader(*args,**kwargs)}
    profiles = [by_id[k] for k in ids]
    assert [len(p["texts"]) for p in profiles] == [1,3,6,15,49]
    return profiles
run.build_profiles = select
name=sys.argv[1]
raise SystemExit(run.main(["--backend",name,"--order-seed","42","--output","results/pilot5_v1/"+name]))
