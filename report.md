HSPICETool 0.1.0 selfcheck  2026-12-13T02:10:00
work directory: /home/ejestallo/Embedded-Silicon/HSPICETool/hspicetool_selfcheck
simulator command: hspice -i <stem>.sp -o <stem> (run in output/<run>/); assumed HSPICE 2020 or later, ASCII output POST=2 POST_VERSION=2001
main case: 2 deck(s) per run, one simulator job each: hspice -i rc.sp -o rc and hspice -i rc__p2.sp -o rc__p2 (the second .TRAN, swept over cval, is in the second deck so that each deck holds one .TRAN and its results are numbered 0)
circuit rc.sp: vin in 0 dc 1 ac 1 pulse(0 1 0 1n 1n 50u 100u); r1 in out rval; c1 out 0 cval; R = 1k (corner r2k: 2k), C = 1n; tau = R*C, fc = 1/(2*pi*R*C); temperatures 27 125 C
expected conventions: vp in degrees; onoise/inoise one-sided in V/sqrt(Hz); HB phasors in peak amplitude; k = 1.380649e-23 J/K, T = temp + 273.15 K

running 9 deck(s), 1 at a time: hspice -i rc.sp -o rc
  rnom_27C             ok              9.4 s  errors 0  warnings 0
  rnom_27C [TRAN #2]   ok              6.0 s  errors 0  warnings 0
  rnom_125C            ok              6.1 s  errors 0  warnings 0
  rnom_125C [TRAN #2]  ok              6.1 s  errors 0  warnings 0
  r2k_27C              ok              6.0 s  errors 0  warnings 0
  r2k_27C [TRAN #2]    ok              6.1 s  errors 0  warnings 0
  r2k_125C             ok              6.0 s  errors 0  warnings 0
  r2k_125C [TRAN #2]   ok              6.1 s  errors 0  warnings 0
  mc/rnom_27C          ok             21.3 s  errors 0  warnings 0

---- decks ----
PASS  deck.main  decks of the main setup written without problems  got 8 deck(s)  expected no problem  tol -
PASS  deck.mc  decks of the mc setup written without problems  got 1 deck(s)  expected no problem  tol -

---- run status ----
PASS  run.rnom_27C  run status of rnom_27C (listings output/rnom_27C/rc.lis, output/rnom_27C/rc__p2.lis)  got rc.lis ok: 1 x job concluded, 0 errors, 0 warnings; rc__p2.lis ok: 3 x job concluded, 0 errors, 0 warnings  expected job concluded, 0 errors in every listing  tol -
PASS  run.rnom_125C  run status of rnom_125C (listings output/rnom_125C/rc.lis, output/rnom_125C/rc__p2.lis)  got rc.lis ok: 1 x job concluded, 0 errors, 0 warnings; rc__p2.lis ok: 3 x job concluded, 0 errors, 0 warnings  expected job concluded, 0 errors in every listing  tol -
PASS  run.r2k_27C  run status of r2k_27C (listings output/r2k_27C/rc.lis, output/r2k_27C/rc__p2.lis)  got rc.lis ok: 1 x job concluded, 0 errors, 0 warnings; rc__p2.lis ok: 3 x job concluded, 0 errors, 0 warnings  expected job concluded, 0 errors in every listing  tol -
PASS  run.r2k_125C  run status of r2k_125C (listings output/r2k_125C/rc.lis, output/r2k_125C/rc__p2.lis)  got rc.lis ok: 1 x job concluded, 0 errors, 0 warnings; rc__p2.lis ok: 3 x job concluded, 0 errors, 0 warnings  expected job concluded, 0 errors in every listing  tol -

---- files ----
PASS  files.rnom_27C  result files of rnom_27C: rc.sw0 rc.ac0 rc.tr0 rc.ma0 rc.mt0 rc.lis rc__p2.tr0 rc__p2.mt0 rc__p2.lis  got all present  expected all present  tol -
PASS  files.rnom_125C  result files of rnom_125C: rc.sw0 rc.ac0 rc.tr0 rc.ma0 rc.mt0 rc.lis rc__p2.tr0 rc__p2.mt0 rc__p2.lis  got all present  expected all present  tol -
PASS  files.r2k_27C  result files of r2k_27C: rc.sw0 rc.ac0 rc.tr0 rc.ma0 rc.mt0 rc.lis rc__p2.tr0 rc__p2.mt0 rc__p2.lis  got all present  expected all present  tol -
PASS  files.r2k_125C  result files of r2k_125C: rc.sw0 rc.ac0 rc.tr0 rc.ma0 rc.mt0 rc.lis rc__p2.tr0 rc__p2.mt0 rc__p2.lis  got all present  expected all present  tol -

---- reader structure ----
PASS  struct.tran_x  name of the independent variable of the transient file rc.tr0 (reader assumption A1)  got 'TIME' in all 4 runs; rc.tr0 header counts 0004 0000 0000 0000 0000 2001 (fields 1+2+3 = 4 = 4 names) in all 4 runs  expected 'time'  tol -
PASS  struct.dc_x  name of the independent variable of the DC file rc.sw0 of .DC vin (the reader takes the first name, whatever it is)  got 'VOLTS' in all 4 runs; rc.sw0 header counts 0004 0000 0000 0000 0000 2001 (fields 1+2+3 = 4 = 4 names) in all 4 runs  expected 'volts' (observed 2026-12-12) or 'vin' (the swept source)  tol -
PASS  struct.swept  swept TRAN rc__p2.tr0 (second deck): one table per sweep value, each led by its value (reader R5)  got 3 tables, sweep 'cval', values 5e-10 1e-09 2e-09 in all 4 runs; rc__p2.tr0 header counts 0004 0000 0001 0000 0000 2001 (fields 1+2+3 = 5 = 5 names) in all 4 runs  expected 3 tables, sweep 'cval', values 0.5n 1n 2n  tol -
PASS  struct.ac_cols  AC file rc.ac0: v(out) complex (2 columns), vdb(out) vp(out) onoise inoise one real column each (reader R6/A3)  got v(out) complex, vdb(out) real, vp(out) real, onoise real, inoise real in all 4 runs; rc.ac0 header counts 0002 0004 0000 0000 0000 2001 (fields 1+2+3 = 6 = 6 names) in all 4 runs  expected v(out) complex, vdb(out) real, vp(out) real, onoise real, inoise real  tol -
PASS  struct.noise_names  AC file rc.ac0: onoise and inoise found by name lookup (names such as inoise(mag can be cut by a header line break, first server run 2026-12-12; the joined names are listed)  got onoise -> 'onoise(mag', inoise -> 'inoise(mag'; header lines of fixed length 80, tokens joined, joined across line breaks: inoise(m+ag in all 4 runs  expected onoise and inoise found  tol -
PASS  struct.inferred  no 'layout inferred' warning: every file matches the layout expected from the deck  got none  expected none  tol -
PASS  struct.time_repeat  does a time value repeat in a transient table (rc.tr0, rc__p2.tr0)?  got no repeated time value in 16 tables  expected no repeat  tol -

---- DC ----
PASS  dc.vout.rnom_27C  DC sweep of vin 0..1 V: v(out) = v(in) = vin (C open, no current in R)  got 0 V @ 0 V  expected 0 V (max |v(out)-v(in)| 0 V)  tol abs 1 uV
PASS  dc.ivin.rnom_27C  DC sweep: i(vin) = 0 (no DC path through C)  got 0 A @ 0 V  expected 0 A  tol abs 1 nA
PASS  dc.vout.rnom_125C  DC sweep of vin 0..1 V: v(out) = v(in) = vin (C open, no current in R)  got 0 V @ 0 V  expected 0 V (max |v(out)-v(in)| 0 V)  tol abs 1 uV
PASS  dc.ivin.rnom_125C  DC sweep: i(vin) = 0 (no DC path through C)  got 0 A @ 0 V  expected 0 A  tol abs 1 nA
PASS  dc.vout.r2k_27C  DC sweep of vin 0..1 V: v(out) = v(in) = vin (C open, no current in R)  got 0 V @ 0 V  expected 0 V (max |v(out)-v(in)| 0 V)  tol abs 1 uV
PASS  dc.ivin.r2k_27C  DC sweep: i(vin) = 0 (no DC path through C)  got 0 A @ 0 V  expected 0 A  tol abs 1 nA
PASS  dc.vout.r2k_125C  DC sweep of vin 0..1 V: v(out) = v(in) = vin (C open, no current in R)  got 0 V @ 0 V  expected 0 V (max |v(out)-v(in)| 0 V)  tol abs 1 uV
PASS  dc.ivin.r2k_125C  DC sweep: i(vin) = 0 (no DC path through C)  got 0 A @ 0 V  expected 0 A  tol abs 1 nA

---- AC ----
PASS  ac.mag.rnom_27C  |v(out)| = 1/sqrt(1+(f/fc)^2), fc = 1/(2*pi*R*C) = 159.15 kHz (R = 1 kOhm, C = 1 nF)  got 140.44 mV @ 1.122 MHz  expected 140.44 mV (rel err 6.93e-07, worst of 101 points)  tol rel 1e-3
PASS  ac.phase.rnom_27C  phase of v(out) = -atan(f/fc), fc = 1/(2*pi*R*C) = 159.15 kHz (R = 1 kOhm, C = 1 nF)  got -38.3442 deg @ 125.89 kHz  expected -38.3442 deg (worst of 101 points)  tol abs 0.1 deg
PASS  ac.vdb.rnom_27C  vdb(out) = 20*log10|v(out)| of the complex v(out) in the same file  got -39.96404 dB @ 15.849 MHz  expected -39.96403 dB (worst of 101 points)  tol abs 1e-3 dB
PASS  ac.vp.rnom_27C  vp(out) = phase of the complex v(out) in DEGREES (HSPICE VP type)  got -65.84092 @ 354.81 kHz  expected -65.84093 deg (worst of 101 points)  tol abs 0.01 deg
PASS  ac.bw.rnom_27C  wavemath bw(v(out)) = 3.000 dB below the value at f0 = 1 kHz: fc*sqrt((1+(f0/fc)^2)*10^(3/10)-1)  got 158.77 kHz  expected 158.78 kHz  tol rel 0.2 %
PASS  ac.mag.rnom_125C  |v(out)| = 1/sqrt(1+(f/fc)^2), fc = 1/(2*pi*R*C) = 159.15 kHz (R = 1 kOhm, C = 1 nF)  got 140.44 mV @ 1.122 MHz  expected 140.44 mV (rel err 6.93e-07, worst of 101 points)  tol rel 1e-3
PASS  ac.phase.rnom_125C  phase of v(out) = -atan(f/fc), fc = 1/(2*pi*R*C) = 159.15 kHz (R = 1 kOhm, C = 1 nF)  got -38.3442 deg @ 125.89 kHz  expected -38.3442 deg (worst of 101 points)  tol abs 0.1 deg
PASS  ac.vdb.rnom_125C  vdb(out) = 20*log10|v(out)| of the complex v(out) in the same file  got -39.96404 dB @ 15.849 MHz  expected -39.96403 dB (worst of 101 points)  tol abs 1e-3 dB
PASS  ac.vp.rnom_125C  vp(out) = phase of the complex v(out) in DEGREES (HSPICE VP type)  got -65.84092 @ 354.81 kHz  expected -65.84093 deg (worst of 101 points)  tol abs 0.01 deg
PASS  ac.bw.rnom_125C  wavemath bw(v(out)) = 3.000 dB below the value at f0 = 1 kHz: fc*sqrt((1+(f0/fc)^2)*10^(3/10)-1)  got 158.77 kHz  expected 158.78 kHz  tol rel 0.2 %
PASS  ac.mag.r2k_27C  |v(out)| = 1/sqrt(1+(f/fc)^2), fc = 1/(2*pi*R*C) = 79.577 kHz (R = 2 kOhm, C = 1 nF)  got 10.018 mV @ 7.9433 MHz  expected 10.018 mV (rel err 5.17e-07, worst of 101 points)  tol rel 1e-3
PASS  ac.phase.r2k_27C  phase of v(out) = -atan(f/fc), fc = 1/(2*pi*R*C) = 79.577 kHz (R = 2 kOhm, C = 1 nF)  got -54.6544 deg @ 112.2 kHz  expected -54.6544 deg (worst of 101 points)  tol abs 0.1 deg
PASS  ac.vdb.r2k_27C  vdb(out) = 20*log10|v(out)| of the complex v(out) in the same file  got -39.98463 dB @ 7.9433 MHz  expected -39.98464 dB (worst of 101 points)  tol abs 1e-3 dB
PASS  ac.vp.r2k_27C  vp(out) = phase of the complex v(out) in DEGREES (HSPICE VP type)  got -68.25630 @ 199.53 kHz  expected -68.25629 deg (worst of 101 points)  tol abs 0.01 deg
PASS  ac.bw.r2k_27C  wavemath bw(v(out)) = 3.000 dB below the value at f0 = 1 kHz: fc*sqrt((1+(f0/fc)^2)*10^(3/10)-1)  got 79.399 kHz  expected 79.401 kHz  tol rel 0.2 %
PASS  ac.mag.r2k_125C  |v(out)| = 1/sqrt(1+(f/fc)^2), fc = 1/(2*pi*R*C) = 79.577 kHz (R = 2 kOhm, C = 1 nF)  got 10.018 mV @ 7.9433 MHz  expected 10.018 mV (rel err 5.17e-07, worst of 101 points)  tol rel 1e-3
PASS  ac.phase.r2k_125C  phase of v(out) = -atan(f/fc), fc = 1/(2*pi*R*C) = 79.577 kHz (R = 2 kOhm, C = 1 nF)  got -54.6544 deg @ 112.2 kHz  expected -54.6544 deg (worst of 101 points)  tol abs 0.1 deg
PASS  ac.vdb.r2k_125C  vdb(out) = 20*log10|v(out)| of the complex v(out) in the same file  got -39.98463 dB @ 7.9433 MHz  expected -39.98464 dB (worst of 101 points)  tol abs 1e-3 dB
PASS  ac.vp.r2k_125C  vp(out) = phase of the complex v(out) in DEGREES (HSPICE VP type)  got -68.25630 @ 199.53 kHz  expected -68.25629 deg (worst of 101 points)  tol abs 0.01 deg
PASS  ac.bw.r2k_125C  wavemath bw(v(out)) = 3.000 dB below the value at f0 = 1 kHz: fc*sqrt((1+(f0/fc)^2)*10^(3/10)-1)  got 79.399 kHz  expected 79.401 kHz  tol rel 0.2 %

---- NOISE ----
PASS  noise.onoise.rnom_27C  onoise at 1 kHz = sqrt(4*k*T*R)*|H(1k)|, T = 300.15 K, R = 1 kOhm, one-sided V/sqrt(Hz)  got 4.0713 nV/sqrt(Hz)  expected 4.0713 nV/sqrt(Hz)  tol rel 1 %
PASS  noise.inoise.rnom_27C  inoise at 1 kHz = onoise/|H| = sqrt(4*k*T*R), T = 300.15 K  got 4.0713 nV/sqrt(Hz)  expected 4.0714 nV/sqrt(Hz)  tol rel 1 %
PASS  noise.rms.rnom_27C  wavemath rmsnoise(onoise, 1k, 100meg) = sqrt(4kTR*fc*(atan(f2/fc)-atan(f1/fc)))  got 2.03 uV  expected 2.0306 uV  tol rel 1 %
PASS  noise.onoise.rnom_125C  onoise at 1 kHz = sqrt(4*k*T*R)*|H(1k)|, T = 398.15 K, R = 1 kOhm, one-sided V/sqrt(Hz)  got 4.689 nV/sqrt(Hz)  expected 4.6891 nV/sqrt(Hz)  tol rel 1 %
PASS  noise.inoise.rnom_125C  inoise at 1 kHz = onoise/|H| = sqrt(4*k*T*R), T = 398.15 K  got 4.6891 nV/sqrt(Hz)  expected 4.6892 nV/sqrt(Hz)  tol rel 1 %
PASS  noise.rms.rnom_125C  wavemath rmsnoise(onoise, 1k, 100meg) = sqrt(4kTR*fc*(atan(f2/fc)-atan(f1/fc)))  got 2.338 uV  expected 2.3387 uV  tol rel 1 %
PASS  noise.onoise.r2k_27C  onoise at 1 kHz = sqrt(4*k*T*R)*|H(1k)|, T = 300.15 K, R = 2 kOhm, one-sided V/sqrt(Hz)  got 5.7573 nV/sqrt(Hz)  expected 5.7573 nV/sqrt(Hz)  tol rel 1 %
PASS  noise.inoise.r2k_27C  inoise at 1 kHz = onoise/|H| = sqrt(4*k*T*R), T = 300.15 K  got 5.7577 nV/sqrt(Hz)  expected 5.7578 nV/sqrt(Hz)  tol rel 1 %
PASS  noise.rms.r2k_27C  wavemath rmsnoise(onoise, 1k, 100meg) = sqrt(4kTR*fc*(atan(f2/fc)-atan(f1/fc)))  got 2.0264 uV  expected 2.027 uV  tol rel 1 %
PASS  noise.onoise.r2k_125C  onoise at 1 kHz = sqrt(4*k*T*R)*|H(1k)|, T = 398.15 K, R = 2 kOhm, one-sided V/sqrt(Hz)  got 6.6309 nV/sqrt(Hz)  expected 6.6309 nV/sqrt(Hz)  tol rel 1 %
PASS  noise.inoise.r2k_125C  inoise at 1 kHz = onoise/|H| = sqrt(4*k*T*R), T = 398.15 K  got 6.6314 nV/sqrt(Hz)  expected 6.6315 nV/sqrt(Hz)  tol rel 1 %
PASS  noise.rms.r2k_125C  wavemath rmsnoise(onoise, 1k, 100meg) = sqrt(4kTR*fc*(atan(f2/fc)-atan(f1/fc)))  got 2.3339 uV  expected 2.3346 uV  tol rel 1 %
PASS  noise.temp.rnom  onoise(1k) rnom_125C / rnom_27C = sqrt(T2/T1), T in K (ideal R, no tempco)  got 1.15174  expected 1.15174  tol rel 0.5 %
PASS  noise.temp.r2k  onoise(1k) r2k_125C / r2k_27C = sqrt(T2/T1), T in K (ideal R, no tempco)  got 1.15174  expected 1.15174  tol rel 0.5 %

---- TRAN ----
PASS  tran.wave.rnom_27C  v(out)(t) = exact response to the 1 ns ramp then hold: 1-(tau/tr)*(exp(tr/tau)-1)*exp(-t/tau) after the edge, tau = R*C = 1 us  got 187.44 uV @ 500 ps  expected 124.98 uV (worst of 1009 points)  tol abs 2 mV
PASS  tran.risetime.rnom_27C  wavemath risetime(v(out)) = tau*ln((1-0.1*vend)/(1-0.9*vend)), vend = v(out)(tstop) (tau*ln 9 for vend -> 1), tau = 1 us  got 2.1968 us  expected 2.1968 us  tol rel 1 %
PASS  tran.wave.rnom_125C  v(out)(t) = exact response to the 1 ns ramp then hold: 1-(tau/tr)*(exp(tr/tau)-1)*exp(-t/tau) after the edge, tau = R*C = 1 us  got 187.44 uV @ 500 ps  expected 124.98 uV (worst of 1009 points)  tol abs 2 mV
PASS  tran.risetime.rnom_125C  wavemath risetime(v(out)) = tau*ln((1-0.1*vend)/(1-0.9*vend)), vend = v(out)(tstop) (tau*ln 9 for vend -> 1), tau = 1 us  got 2.1968 us  expected 2.1968 us  tol rel 1 %
PASS  tran.wave.r2k_27C  v(out)(t) = exact response to the 1 ns ramp then hold: 1-(tau/tr)*(exp(tr/tau)-1)*exp(-t/tau) after the edge, tau = R*C = 2 us  got 93.734 uV @ 500 ps  expected 62.495 uV (worst of 1009 points)  tol abs 2 mV
PASS  tran.risetime.r2k_27C  wavemath risetime(v(out)) = tau*ln((1-0.1*vend)/(1-0.9*vend)), vend = v(out)(tstop) (tau*ln 9 for vend -> 1), tau = 2 us  got 4.2782 us  expected 4.2782 us  tol rel 1 %
PASS  tran.wave.r2k_125C  v(out)(t) = exact response to the 1 ns ramp then hold: 1-(tau/tr)*(exp(tr/tau)-1)*exp(-t/tau) after the edge, tau = R*C = 2 us  got 93.734 uV @ 500 ps  expected 62.495 uV (worst of 1009 points)  tol abs 2 mV
PASS  tran.risetime.r2k_125C  wavemath risetime(v(out)) = tau*ln((1-0.1*vend)/(1-0.9*vend)), vend = v(out)(tstop) (tau*ln 9 for vend -> 1), tau = 2 us  got 4.2782 us  expected 4.2782 us  tol rel 1 %

---- swept TRAN ----
PASS  sweep.risetime.rnom_27C  wavemath risetime per member of rc__p2.tr0 = R*C*ln((1-0.1*vend)/(1-0.9*vend)) for C = 0.5n/1n/2n  got 1.0986 us @ C=0.5n  expected 1.0986 us (members 1.099 us 2.197 us 4.278 us)  tol rel 1 %
PASS  sweep.meas.rnom_27C  trise rows of the swept rc__p2.mt0 = R*C*ln 9 per C (rows matched by the cval column)  got 1.099 us @ C=500 pF  expected 1.0986 us  tol rel 1 %
PASS  sweep.risetime.rnom_125C  wavemath risetime per member of rc__p2.tr0 = R*C*ln((1-0.1*vend)/(1-0.9*vend)) for C = 0.5n/1n/2n  got 1.0986 us @ C=0.5n  expected 1.0986 us (members 1.099 us 2.197 us 4.278 us)  tol rel 1 %
PASS  sweep.meas.rnom_125C  trise rows of the swept rc__p2.mt0 = R*C*ln 9 per C (rows matched by the cval column)  got 1.099 us @ C=500 pF  expected 1.0986 us  tol rel 1 %
PASS  sweep.risetime.r2k_27C  wavemath risetime per member of rc__p2.tr0 = R*C*ln((1-0.1*vend)/(1-0.9*vend)) for C = 0.5n/1n/2n  got 2.1968 us @ C=0.5n  expected 2.1968 us (members 2.197 us 4.278 us 6.612 us)  tol rel 1 %
PASS  sweep.meas.r2k_27C  trise rows of the swept rc__p2.mt0 = R*C*ln 9 per C (rows matched by the cval column)  got 2.197 us @ C=500 pF  expected 2.1972 us  tol rel 1 %
PASS  sweep.risetime.r2k_125C  wavemath risetime per member of rc__p2.tr0 = R*C*ln((1-0.1*vend)/(1-0.9*vend)) for C = 0.5n/1n/2n  got 2.1968 us @ C=0.5n  expected 2.1968 us (members 2.197 us 4.278 us 6.612 us)  tol rel 1 %
PASS  sweep.meas.r2k_125C  trise rows of the swept rc__p2.mt0 = R*C*ln 9 per C (rows matched by the cval column)  got 2.197 us @ C=500 pF  expected 2.1972 us  tol rel 1 %

---- measures ----
PASS  meas.trise.rnom_27C  trise (TRIG v(out)=0.1 TARG v(out)=0.9) from rc.mt0 = tau*ln 9, tau = 1 us  got 2.197 us  expected 2.1972 us  tol rel 1 %
PASS  meas.vfinal.rnom_27C  vfinal (FIND v(out) AT=9u) from rc.mt0 = 1-(tau/tr)*(exp(tr/tau)-1)*exp(-9us/tau)  got 999.9 mV  expected 999.88 mV  tol abs 2 mV
PASS  meas.f3db.rnom_27C  f3db (WHEN vdb(out)=-3.0103) from rc.ma0 = fc*sqrt(10^(3.0103/10)-1)  got 159.2 kHz  expected 159.15 kHz  tol rel 0.2 %
PASS  meas.gdc.rnom_27C  gdc (FIND vdb(out) AT=1k) from rc.ma0 = -10*log10(1+(1k/fc)^2)  got -0.000171 dB  expected -0.000171 dB  tol abs 1e-3 dB
PASS  meas.vfail.rnom_27C  vfail (WHEN v(out)=2, cannot succeed) is reported as failed  got failed (written as 'failed' in the file, read as NaN; the listing shows vfail= failed (line 4043))  expected failed (NaN)  tol -
PASS  meas.temper.rnom_27C  temper column of every measure file present (rc.mt0 rc__p2.mt0 rc.ma0) = run temperature  got temper = 27 in rc.mt0 rc__p2.mt0 rc.ma0  expected 27 in every row  tol abs 1e-6
PASS  meas.trise.rnom_125C  trise (TRIG v(out)=0.1 TARG v(out)=0.9) from rc.mt0 = tau*ln 9, tau = 1 us  got 2.197 us  expected 2.1972 us  tol rel 1 %
PASS  meas.vfinal.rnom_125C  vfinal (FIND v(out) AT=9u) from rc.mt0 = 1-(tau/tr)*(exp(tr/tau)-1)*exp(-9us/tau)  got 999.9 mV  expected 999.88 mV  tol abs 2 mV
PASS  meas.f3db.rnom_125C  f3db (WHEN vdb(out)=-3.0103) from rc.ma0 = fc*sqrt(10^(3.0103/10)-1)  got 159.2 kHz  expected 159.15 kHz  tol rel 0.2 %
PASS  meas.gdc.rnom_125C  gdc (FIND vdb(out) AT=1k) from rc.ma0 = -10*log10(1+(1k/fc)^2)  got -0.000171 dB  expected -0.000171 dB  tol abs 1e-3 dB
PASS  meas.vfail.rnom_125C  vfail (WHEN v(out)=2, cannot succeed) is reported as failed  got failed (written as 'failed' in the file, read as NaN; the listing shows vfail= failed (line 4043))  expected failed (NaN)  tol -
PASS  meas.temper.rnom_125C  temper column of every measure file present (rc.mt0 rc__p2.mt0 rc.ma0) = run temperature  got temper = 125 in rc.mt0 rc__p2.mt0 rc.ma0  expected 125 in every row  tol abs 1e-6
PASS  meas.trise.r2k_27C  trise (TRIG v(out)=0.1 TARG v(out)=0.9) from rc.mt0 = tau*ln 9, tau = 2 us  got 4.394 us  expected 4.3944 us  tol rel 1 %
PASS  meas.vfinal.r2k_27C  vfinal (FIND v(out) AT=9u) from rc.mt0 = 1-(tau/tr)*(exp(tr/tau)-1)*exp(-9us/tau)  got 988.9 mV  expected 988.89 mV  tol abs 2 mV
PASS  meas.f3db.r2k_27C  f3db (WHEN vdb(out)=-3.0103) from rc.ma0 = fc*sqrt(10^(3.0103/10)-1)  got 79.58 kHz  expected 79.577 kHz  tol rel 0.2 %
PASS  meas.gdc.r2k_27C  gdc (FIND vdb(out) AT=1k) from rc.ma0 = -10*log10(1+(1k/fc)^2)  got -0.000686 dB  expected -0.000686 dB  tol abs 1e-3 dB
PASS  meas.vfail.r2k_27C  vfail (WHEN v(out)=2, cannot succeed) is reported as failed  got failed (written as 'failed' in the file, read as NaN; the listing shows vfail= failed (line 4043))  expected failed (NaN)  tol -
PASS  meas.temper.r2k_27C  temper column of every measure file present (rc.mt0 rc__p2.mt0 rc.ma0) = run temperature  got temper = 27 in rc.mt0 rc__p2.mt0 rc.ma0  expected 27 in every row  tol abs 1e-6
PASS  meas.trise.r2k_125C  trise (TRIG v(out)=0.1 TARG v(out)=0.9) from rc.mt0 = tau*ln 9, tau = 2 us  got 4.394 us  expected 4.3944 us  tol rel 1 %
PASS  meas.vfinal.r2k_125C  vfinal (FIND v(out) AT=9u) from rc.mt0 = 1-(tau/tr)*(exp(tr/tau)-1)*exp(-9us/tau)  got 988.9 mV  expected 988.89 mV  tol abs 2 mV
PASS  meas.f3db.r2k_125C  f3db (WHEN vdb(out)=-3.0103) from rc.ma0 = fc*sqrt(10^(3.0103/10)-1)  got 79.58 kHz  expected 79.577 kHz  tol rel 0.2 %
PASS  meas.gdc.r2k_125C  gdc (FIND vdb(out) AT=1k) from rc.ma0 = -10*log10(1+(1k/fc)^2)  got -0.000686 dB  expected -0.000686 dB  tol abs 1e-3 dB
PASS  meas.vfail.r2k_125C  vfail (WHEN v(out)=2, cannot succeed) is reported as failed  got failed (written as 'failed' in the file, read as NaN; the listing shows vfail= failed (line 4043))  expected failed (NaN)  tol -
PASS  meas.temper.r2k_125C  temper column of every measure file present (rc.mt0 rc__p2.mt0 rc.ma0) = run temperature  got temper = 125 in rc.mt0 rc__p2.mt0 rc.ma0  expected 125 in every row  tol abs 1e-6

---- corners ----
PASS  corners.table  RunSet.measure_table(): every run x every scalar measure  got 4 runs x 5 measures: runs r2k_27C r2k_125C rnom_27C rnom_125C; measures f3db gdc trise vfinal vfail  expected 4 runs (rnom_27C rnom_125C r2k_27C r2k_125C) x trise vfinal vfail f3db gdc  tol -

---- Monte Carlo ----
PASS  mc.run  run status of rnom_27C (listing mc/output/rnom_27C/rc.lis)  got ok: 30 x job concluded, 0 errors, 0 warnings  expected job concluded, 0 errors  tol -
PASS  mc.tables  Monte Carlo .tr0: one table per sample, each led by its sweep value  got 30 tables, sweep 'MONTE_CARLO', values 1 2 3 ... 30  expected 30 tables  tol -
PASS  mc.rows  Monte Carlo .mt0: one row per sample with a trise column  got 30 rows, columns index trise temper alter# (sweep columns: index)  expected 30 rows  tol -
PASS  mc.order  table k of .tr0 belongs to row k of .mt0: risetime(v(out)) of each table = its trise row  got sample 11: waveform 2.3994 us, measure 2.4004 us  expected equal per sample  tol rel 1 %
PASS  mc.mean  mean of trise over the samples = R*C*ln 9 with R = agauss(1k,100,3) (loose statistical check)  got 2.2061 us  expected 2.1972 us  tol rel 3 %

---- RF ----
SKIP  rf  RF checks (HB, .LIN)  got not requested  expected -  tol -
      run with --rf to include them

---- phase noise ----
SKIP  pn  phase-noise checks (HBOSC, PHASENOISE)  got not requested  expected -  tol -
      run with --pn to include them

(60 waveform/measure file(s) deleted after the PASS; decks, listings and this report are kept -- use --keep to keep them)
full report: /home/ejestallo/Embedded-Silicon/HSPICETool/hspicetool_selfcheck/selfcheck_report.txt
SELFCHECK PASS: 105 checks, 2 skipped
