HSPICETool selfcheck: van der Pol LC oscillator for .HBOSC and .PHASENOISE (ideal elements only, no PDK)
.param lval=10u cval=1n rval=2k gneg=1m gcub=0.6666667m
l1 out 0 lval
c1 out 0 cval
r1 out 0 rval
g1 out 0 cur='-gneg*v(out)+gcub*v(out)*v(out)*v(out)'
.end
