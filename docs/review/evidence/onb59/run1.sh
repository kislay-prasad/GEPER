#!/bin/bash
# usage: run1.sh model tag
S=/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/onb59
export GEPER_CACHE_DIR=$S/cache TORCH_HOME=$S/torch_home GEPER_PLUGIN_CACHE_DIR=$S/cache/plugin_model_cache
export PYTHONPATH=/home/user/GEPER/geper:/home/user/GEPER/geper/hyena-dna
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1
mkdir -p $S/raw $S/logs
cd $S   # not inside the repo
$S/${VENV:-v312}/bin/python -I -c "import sys,runpy; sys.path[:0]=['/home/user/GEPER/geper','/home/user/GEPER/geper/hyena-dna']; sys.argv=['h']+sys.argv[1:]; runpy.run_path('/home/user/GEPER/docs/review/evidence/onb59/onb59_harness.py', run_name='__main__')" $1 $2 $S/raw > $S/logs/$1_$2.out 2> $S/logs/$1_$2.err
echo exit=$? >> $S/logs/$1_$2.out
tail -3 $S/logs/$1_$2.out
