-- Source-bearing saved-field workbench transport to the SAME canonical writer.
local source=debug.getinfo(1,'S').source:sub(2):gsub('\\','/')
local directory=assert(source:match('^(.*)/'))
local native_path=assert(loadfile(assert(arg[3],'native path resource required')))()
local spec=dofile(native_path(assert(arg[1],'tracing IOB specification required')))
local mode=assert(arg[2],'tracing operation required')
assert(mode=='build' or mode=='verify','unsupported tracing workbench operation')
spec.seed_iob=native_path(spec.seed_iob)
if not spec.preserve_canonical_output then spec.output_iob=native_path(spec.output_iob) end
for index,path in ipairs(spec.bootstrap_paths or {}) do spec.bootstrap_paths[index]=native_path(path) end
for _,row in ipairs(spec.instances) do if not spec.preserve_canonical_instances then row.path=native_path(row.path) end end
for _,row in ipairs(spec.response_fields or {}) do row.path=native_path(row.path) end
if spec.scalar_binding then spec.scalar_binding=native_path(spec.scalar_binding) end
assert(loadfile(directory..'/iob_core.lua'))()(spec,mode,native_path)
if spec.role=='independent_rf_tracing_iob' then print(mode=='build' and 'INDEPENDENT_RF_TRACING_IOB=PASS' or 'INDEPENDENT_RF_TRACING_IOB_REOPEN=PASS') end

if spec.role=='dual_cone_tracing_iob' then print(mode=='build' and 'DUAL_CONE_TRACING_IOB=PASS' or 'DUAL_CONE_TRACING_IOB_REOPEN=PASS') end

if spec.role=='independent_oa_tracing_iob' then print(mode=='build' and 'INDEPENDENT_OA_TRACING_IOB=PASS' or 'INDEPENDENT_OA_TRACING_IOB_REOPEN=PASS') end

if spec.role=='rf_ip_tracing_iob' then print(mode=='build' and 'RF_IP_TRACING_IOB=PASS' or 'RF_IP_TRACING_IOB_REOPEN=PASS') end

if spec.role=='ip_mr_sampled_tracing_iob' then print(mode=='build' and 'IP_MR_SAMPLED_TRACING_IOB=PASS' or 'IP_MR_SAMPLED_TRACING_IOB_REOPEN=PASS') end

if spec.role=='static_world_tracing_iob' then print(mode=='build' and 'STATIC_WORLD_TRACING_IOB=PASS' or 'STATIC_WORLD_TRACING_IOB_REOPEN=PASS') end

if spec.role=='neutral_sampled_tracing_iob' or spec.role=='neutral_multi_sampled_tracing_iob' then print(mode=='build' and 'NEUTRAL_SAMPLED_TRACING_IOB=PASS' or 'NEUTRAL_SAMPLED_TRACING_IOB_REOPEN=PASS') end

if spec.role=='split_scalar_world_tracing_iob' then print(mode=='build' and 'SPLIT_SCALAR_WORLD_TRACING=PASS' or 'SPLIT_SCALAR_WORLD_TRACING_REOPEN=PASS') end

if spec.role=='assembly_pulse_tracing_iob' then print(mode=='build' and 'ASSEMBLY_PULSE_TRACING_IOB=PASS' or 'ASSEMBLY_PULSE_TRACING_IOB_REOPEN=PASS') end

if spec.role=='regional_static_tracing_iob' then print(mode=='build' and 'REGIONAL_STATIC_TRACING_IOB=PASS' or 'REGIONAL_STATIC_TRACING_IOB_REOPEN=PASS') end
