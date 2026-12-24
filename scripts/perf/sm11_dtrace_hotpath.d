/*
 * Aggregate call counts and self-time (entry→return) for SM11 + scheduler + CPU ops.
 *
 *   dtrace -DDURATION=25 -s scripts/perf/sm11_dtrace_hotpath.d -p PID
 */
#pragma D option quiet
/* Shell substitutes __DURATION_SEC__ with an integer before running dtrace. */

dtrace:::BEGIN
{
	printf("sm11_dtrace_hotpath: pid %d  window %ds\n", $target, __DURATION_SEC__);
	printf("drive decode now; aggregates on exit.\n\n");
}

pid$target:libggml-sm11.so:*sm11_buffer_get_tensor*:entry
{
	self->ts_get = timestamp;
}
pid$target:libggml-sm11.so:*sm11_buffer_get_tensor*:return
/self->ts_get/
{
	@cnt["sm11_buffer_get_tensor"] = count();
	@us["sm11_buffer_get_tensor"] = sum((timestamp - self->ts_get) / 1000);
	@maxus["sm11_buffer_get_tensor"] = max((timestamp - self->ts_get) / 1000);
	self->ts_get = 0;
}

pid$target:libggml-sm11.so:*sm11_buffer_set_tensor*:entry
{
	self->ts_set = timestamp;
}
pid$target:libggml-sm11.so:*sm11_buffer_set_tensor*:return
/self->ts_set/
{
	@cnt["sm11_buffer_set_tensor"] = count();
	@us["sm11_buffer_set_tensor"] = sum((timestamp - self->ts_set) / 1000);
	self->ts_set = 0;
}

pid$target:libggml-sm11.so:*sm11_buffer_cpy_tensor*:entry
{
	self->ts_cpy = timestamp;
}
pid$target:libggml-sm11.so:*sm11_buffer_cpy_tensor*:return
/self->ts_cpy/
{
	@cnt["sm11_buffer_cpy_tensor"] = count();
	@us["sm11_buffer_cpy_tensor"] = sum((timestamp - self->ts_cpy) / 1000);
	self->ts_cpy = 0;
}

pid$target:libggml-sm11.so:*sm11_context5fence*:entry
{
	@cnt["sm11_fence"] = count();
}

pid$target:libggml-sm11.so:*sm11_upload_tensor*:entry
{
	self->ts_up = timestamp;
}
pid$target:libggml-sm11.so:*sm11_upload_tensor*:return
/self->ts_up/
{
	@cnt["sm11_upload_tensor"] = count();
	@us["sm11_upload_tensor"] = sum((timestamp - self->ts_up) / 1000);
	self->ts_up = 0;
}

pid$target:libggml-sm11.so:*sm11_fallback_dtoh*:entry
{
	@cnt["sm11_fallback_dtoh"] = count();
}
pid$target:libggml-sm11.so:*sm11_fallback_htod*:entry
{
	@cnt["sm11_fallback_htod"] = count();
}

pid$target:libggml-sm11.so:*sm11_backend_graph_compute*:entry
{
	self->ts_sm11g = timestamp;
}
pid$target:libggml-sm11.so:*sm11_backend_graph_compute*:return
/self->ts_sm11g/
{
	@cnt["sm11_backend_graph_compute"] = count();
	@us["sm11_backend_graph_compute"] = sum((timestamp - self->ts_sm11g) / 1000);
	self->ts_sm11g = 0;
}

pid$target:libggml-base.so.1.3.0:ggml_backend_sched_graph_compute:entry
{
	self->ts_sched = timestamp;
}
pid$target:libggml-base.so.1.3.0:ggml_backend_sched_graph_compute:return
/self->ts_sched/
{
	@cnt["ggml_backend_sched_graph_compute"] = count();
	@us["ggml_backend_sched_graph_compute"] = sum((timestamp - self->ts_sched) / 1000);
	self->ts_sched = 0;
}

pid$target:libggml-base.so.1.3.0:*ggml_backend_sched_copy_input*:entry
{
	@cnt["ggml_backend_sched_copy_input"] = count();
}

pid$target:libggml-base.so.1.3.0:ggml_backend_tensor_get:entry
{
	self->ts_tget = timestamp;
}
pid$target:libggml-base.so.1.3.0:ggml_backend_tensor_get:return
/self->ts_tget/
{
	@cnt["ggml_backend_tensor_get"] = count();
	@us["ggml_backend_tensor_get"] = sum((timestamp - self->ts_tget) / 1000);
	self->ts_tget = 0;
}

pid$target:libggml-base.so.1.3.0:ggml_backend_tensor_copy:entry
{
	self->ts_tcopy = timestamp;
}
pid$target:libggml-base.so.1.3.0:ggml_backend_tensor_copy:return
/self->ts_tcopy/
{
	@cnt["ggml_backend_tensor_copy"] = count();
	@us["ggml_backend_tensor_copy"] = sum((timestamp - self->ts_tcopy) / 1000);
	self->ts_tcopy = 0;
}

pid$target:libggml-base.so.1.3.0:ggml_backend_synchronize:entry
{
	@cnt["ggml_backend_synchronize"] = count();
}

pid$target:libggml-cpu-haswell.so:ggml_compute_forward_mul_mat:entry
{
	self->ts_mm = timestamp;
}
pid$target:libggml-cpu-haswell.so:ggml_compute_forward_mul_mat:return
/self->ts_mm/
{
	@cnt["cpu_mul_mat"] = count();
	@us["cpu_mul_mat"] = sum((timestamp - self->ts_mm) / 1000);
	self->ts_mm = 0;
}

pid$target:libggml-cpu-haswell.so:ggml_compute_forward_get_rows:entry
{
	@cnt["cpu_get_rows"] = count();
}

pid$target:libggml-cpu-haswell.so:ggml_compute_forward_set_rows:entry
{
	@cnt["cpu_set_rows"] = count();
}

pid$target:libggml-cpu-haswell.so:ggml_compute_forward_ssm_conv:entry
{
	self->ts_ssm = timestamp;
}
pid$target:libggml-cpu-haswell.so:ggml_compute_forward_ssm_conv:return
/self->ts_ssm/
{
	@cnt["cpu_ssm_conv"] = count();
	@us["cpu_ssm_conv"] = sum((timestamp - self->ts_ssm) / 1000);
	self->ts_ssm = 0;
}

pid$target:libggml-cpu-haswell.so:ggml_graph_compute:entry
{
	self->ts_gcpu = timestamp;
}
pid$target:libggml-cpu-haswell.so:ggml_graph_compute:return
/self->ts_gcpu/
{
	@cnt["cpu_graph_compute"] = count();
	@us["cpu_graph_compute"] = sum((timestamp - self->ts_gcpu) / 1000);
	self->ts_gcpu = 0;
}

tick-__DURATION_SEC__s
{
	exit(0);
}

dtrace:::END
{
	printf("--- counts ---\n");
	printa("%s %@d\n", @cnt);
	printf("\n--- sum_us (entry->return) ---\n");
	printa("%s %@d\n", @us);
	printf("\n--- max_us (sm11_buffer_get_tensor) ---\n");
	printa("%s %@d\n", @maxus);
}