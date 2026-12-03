cd /tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/onb59
for m in hyenadna splicebert spliceformer esm2 rna_fm; do
  for t in A B C; do
    [ "$m$t" = spliceformerA ] && continue
    echo "== $m $t $(date -u +%T)"; ./run1.sh $m $t
  done
done
echo ALLDONE
