HSPICETool selfcheck: passive resistive two-port for .LIN noisecalc=1 (ideal resistors only, no PDK)
p1 in 0 port=1 z0=50
r1 in out 'rser'
r2 out 0 'rshunt'
p2 out 0 port=2 z0=50
.param rser=50 rshunt=200
.end
