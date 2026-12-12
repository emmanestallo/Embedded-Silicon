HSPICETool selfcheck: RC low pass (ideal elements only, no PDK)
vin in 0 dc 1 ac 1 pulse(0 1 0 1n 1n 50u 100u)
r1 in out rval
c1 out 0 cval
.param rval=1k cval=1n
.end
