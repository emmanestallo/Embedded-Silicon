HSPICETool selfcheck: RC two-port between 50 Ohm ports for .LIN (ideal elements only, no PDK)
p1 in 0 port=1 z0=50
r1 in out rval
c1 out 0 cval
p2 out 0 port=2 z0=50
.param rval=1k cval=1n
.end
