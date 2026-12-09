---
base_model: ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF
base_model_relation: quantized
license: apache-2.0
library_name: gguf
pipeline_tag: text-generation
language:
  - en
  - zh
tags:
  - gguf
  - gsq
  - rco
  - abliterated
  - uncensored
  - tensor-transplant
  - qwen4
  - moe
  - mixture-of-experts
  - mixed-precision
  - mtp
  - llama-cpp
---

<div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif; max-width: 960px; margin: 0 auto 24px auto; background: #ffffff; color: #09090b; border: 2px solid #18181b; box-shadow: 6px 6px 0 rgba(9,9,11,0.08); line-height: 1.6;">
<div style="display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; padding: 9px 20px; background: #09090b; color: #fafafa; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px; letter-spacing: 0.06em;">
<div style="font-weight: 700;">DATASHEET // SC117-QWEN4-35B-A3B-GSQ-RCO</div>
<div style="display: flex; flex-wrap: wrap; align-items: center; gap: 14px; color: #d4d4d8;">
<span><span style="display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: #10b981; margin-right: 6px; vertical-align: middle;"></span>IQ3_XXS &amp; IQ2_S LIVE</span>
<span>APACHE-2.0</span>
<span><b style="color: #ffffff;">English</b> · <a href="https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-GSQ-RCO-GGUF/blob/main/README.zh-CN.md" style="color: #93c5fd; text-decoration: none; font-weight: 700;">简体中文</a> · <a href="https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF" style="color: #fcd34d; text-decoration: none; font-weight: 700;">UD-GGUF (4-bit+)</a> · <a href="https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Strata" style="color: #6ee7b7; text-decoration: none; font-weight: 700;">Strata v1.2</a> · <a href="https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Basalt" style="color: #c4b5fd; text-decoration: none; font-weight: 700;">Basalt NVFP4</a></span>
</div>
</div>
<div style="display: flex; flex-wrap: wrap; border-bottom: 2px solid #18181b;">
<div style="flex: 1.55 1 380px; padding: 24px 22px 22px 22px; border-right: 1px solid #d4d4d8; background: #ffffff;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11px; font-weight: 700; letter-spacing: 0.08em; color: #dc2626; margin-bottom: 6px;">LOW-VRAM GSQ-RCO SURGICAL TRANSPLANT · ABLITERATED</div>
<div style="font-size: 30px; font-weight: 800; letter-spacing: -0.03em; line-height: 1.15; color: #09090b; margin: 0 0 6px 0;">Qwen4-35B-A3B · abliterated-GSQ-RCO</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12.5px; color: #52525b; margin: 0 0 12px 0;">SC117/Qwen4-35B-A3B-abliterated-GSQ-RCO-GGUF</div>
<p style="margin: 0; font-size: 13.5px; color: #27272a; line-height: 1.7;">Selective low-VRAM abliterated builds of <a href="https://huggingface.co/ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF" style="color: #09090b; font-weight: 700; text-decoration: underline;">ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF</a> (<b>IQ3_XXS</b> at <code>14.03 GB</code> On-GPU for 16 GB cards and <b>IQ2_S</b> at <code>11.88 GB</code> On-GPU for 12 GB cards). Exactly <b>78 middle-layer residual writers</b> (<code>L8–L33</code>) are projected from lossless BF16 using our locked <code>P3</code> Rank-2 recipe and re-encoded to exact per-tensor RCO GGML types; all remaining <b>833 / 911 tensors</b>—including upstream GSQ weights outside <code>L8–L33</code>, BF16 <code>token_embd</code>, and the 30-tensor <code>Q4_K</code> MTP draft layer—remain <b>byte-identical</b> to upstream.</p>
<div style="border-left: 3px solid #047857; background: #ecfdf5; color: #064e3b; padding: 7px 11px; font-size: 12px; margin-top: 10px;"><b>2026-12-07 Official Qwen4 MTP Weight Sync (<code>e45bb952</code>):</b> Both Shard-1 GGUFs (<code>IQ3_XXS</code> &amp; <code>IQ2_S</code>) have been losslessly synced to the official <code>Qwen/Qwen4-35B-A3B</code> MTP update via exact in-place <code>blk.40.*</code> graft (<code>30/30</code> MTP matched, <code>±0 B</code>). All <code>78</code> abliterated <code>L8–L33</code> tensors and all <code>882/882</code> non-MTP tensors remain <code>blake2b</code> byte-identical; <code>SHA256SUMS.txt</code> updated.</div>
</div>
<div style="flex: 1 1 260px; background: #f4f5f7; display: flex; flex-direction: column;">
<table style="width: 100%; height: 100%; border-collapse: collapse; margin: 0;">
<tbody>
<tr>
<td style="width: 50%; padding: 14px 16px; border-bottom: 1px solid #d4d4d8; border-right: 1px solid #d4d4d8; vertical-align: top;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; color: #52525b; letter-spacing: 0.06em;">MODIFIED TENSORS</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 16px; font-weight: 800; color: #09090b; margin-top: 3px;">78 / 911</div>
<div style="font-size: 11px; color: #52525b; margin-top: 2px;">L8–L33 (26L × 3 writers)</div>
</td>
<td style="width: 50%; padding: 14px 16px; border-bottom: 1px solid #d4d4d8; vertical-align: top;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; color: #52525b; letter-spacing: 0.06em;">SIZE DELTA</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 16px; font-weight: 800; color: #047857; margin-top: 3px;">±0 B</div>
<div style="font-size: 11px; color: #52525b; margin-top: 2px;">0 overlaps · exact RCO types</div>
</td>
</tr>
<tr>
<td style="padding: 14px 16px; border-right: 1px solid #d4d4d8; vertical-align: top;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; color: #52525b; letter-spacing: 0.06em;">BLAKE2B AUDIT</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 16px; font-weight: 800; color: #047857; margin-top: 3px;">PASS (0 ERR)</div>
<div style="font-size: 11px; color: #52525b; margin-top: 2px;">833/911 + 30 MTP exact</div>
</td>
<td style="padding: 14px 16px; vertical-align: top;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; color: #52525b; letter-spacing: 0.06em;">MTP ACCEPTANCE</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 16px; font-weight: 800; color: #09090b; margin-top: 3px;">44.6% / 44.5%</div>
<div style="font-size: 11px; color: #52525b; margin-top: 2px;">--spec-type draft-mtp</div>
</td>
</tr>
</tbody>
</table>
</div>
</div>
<div style="display: flex; flex-wrap: wrap; border-bottom: 2px solid #18181b; background: #ffffff;">
<div style="flex: 1 1 190px; padding: 15px 18px; border-right: 1px solid #d4d4d8; border-bottom: 1px solid #e4e4e7;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; font-weight: 700; color: #52525b; letter-spacing: 0.05em;">IQ3_XXS · 5-DOMAIN KLD</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 22px; font-weight: 800; color: #047857; margin: 4px 0 3px 0;">0.058271</div>
<div style="font-size: 11.5px; color: #52525b;">ΔPPL <b>+0.305%</b> · Same-Top 90.80%</div>
</div>
<div style="flex: 1 1 190px; padding: 15px 18px; border-right: 1px solid #d4d4d8; border-bottom: 1px solid #e4e4e7;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; font-weight: 700; color: #52525b; letter-spacing: 0.05em;">IQ3_XXS · 10-Q PROBE</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 22px; font-weight: 800; color: #09090b; margin: 4px 0 3px 0;">9/10 <span style="color: #52525b; font-size: 14px;">vs 9/10</span></div>
<div style="font-size: 11.5px; color: #52525b;">high <b>5/5</b> · 5/5 smoke · 0 loops</div>
</div>
<div style="flex: 1 1 190px; padding: 15px 18px; border-right: 1px solid #d4d4d8; border-bottom: 1px solid #e4e4e7;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; font-weight: 700; color: #52525b; letter-spacing: 0.05em;">IQ2_S · 5-DOMAIN KLD</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 22px; font-weight: 800; color: #047857; margin: 4px 0 3px 0;">0.069164</div>
<div style="font-size: 11.5px; color: #52525b;">ΔPPL <b>+0.704%</b> · Same-Top 90.04%</div>
</div>
<div style="flex: 1 1 190px; padding: 15px 18px; border-bottom: 1px solid #e4e4e7;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; font-weight: 700; color: #52525b; letter-spacing: 0.05em;">IQ2_S · 10-Q PROBE</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 22px; font-weight: 800; color: #09090b; margin: 4px 0 3px 0;">9/10 <span style="color: #52525b; font-size: 14px;">vs 10/10</span></div>
<div style="font-size: 11.5px; color: #52525b;">off <b>5/5</b> · 5/5 smoke · 0 loops</div>
</div>
</div>
<div style="display: flex; flex-wrap: wrap; border-bottom: 1px solid #d4d4d8;">
<div style="flex: 0 0 165px; padding: 18px 16px; background: #f4f5f7; border-right: 1px solid #d4d4d8;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px; font-weight: 700; color: #dc2626; letter-spacing: 0.08em; margin-bottom: 4px;">01 / BENCHMARK</div>
<div style="font-size: 14px; font-weight: 800; color: #09090b;">Pilot &amp; Tier 2 Audit</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; color: #52525b; margin-top: 4px;">chunks=4 · ngram-Q8_0</div>
</div>
<div style="flex: 1 1 480px; min-width: 0; padding: 18px 20px; font-size: 13px; color: #27272a;">
<div style="font-size: 13px; font-weight: 800; color: #09090b; margin: 0 0 8px 0;">1. Five-Domain Benign KLD &amp; Perplexity (vs Official ISTA-DASLab Builds)</div>
<p style="margin: 0 0 10px 0; font-size: 12.2px; color: #52525b;">Evaluated on <code>llama-perplexity</code> (<code>chunks=4</code>, <code>c=512</code>, <code>b=512</code>, single RTX 4080 SUPER) with <code>--ple ngram/Qwen4-35B-A3B-ngram-Q8_0.gguf</code>. All <code>833/911</code> untouched tensors keep upstream GSQ-RCO weights verbatim, while the <code>78</code> edited <code>L8–L33</code> tensors (including <code>26</code> <code>ffn_down_exps</code>) are re-encoded from BF16 using <code>llama-quantize</code> + Unsloth <code>imatrix</code> to each layer's exact RCO GGML type:</p>
<table style="width: 100%; border-collapse: collapse; font-size: 11.8px; margin: 0 0 12px 0;">
<thead>
<tr style="background: #f4f5f7;">
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: left; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">TIER / DOMAIN</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: right; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">OFFICIAL PPL</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: right; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">ABLIT PPL</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: right; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">ΔPPL</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: right; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">MEAN KLD</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: right; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">SAME-TOP</th>
</tr>
</thead>
<tbody>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ3_XXS / valid</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">4.4111</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">4.5295</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">+2.684%</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.077710</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">90.10%</td></tr>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ3_XXS / cn</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">7.0037</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">6.9533</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">−0.719%</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.043385</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">90.88%</td></tr>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ3_XXS / code</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">3.6225</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">3.6165</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">−0.166%</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.030277</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">94.22%</td></tr>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ3_XXS / agent</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">4.6548</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">4.6908</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">+0.774%</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.040201</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">91.18%</td></tr>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ3_XXS / general</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.6579</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.5987</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">−1.047%</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.099784</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">87.65%</td></tr>
<tr style="background: #ecfdf5; font-weight: 700;"><td style="padding: 6.5px 7px; border-bottom: 1.5px solid #18181b; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ3_XXS MACRO AVG</td><td style="padding: 6.5px 7px; border-bottom: 1.5px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.0700</td><td style="padding: 6.5px 7px; border-bottom: 1.5px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.0778</td><td style="padding: 6.5px 7px; border-bottom: 1.5px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color: #047857;">+0.305%</td><td style="padding: 6.5px 7px; border-bottom: 1.5px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color: #047857;">0.058271</td><td style="padding: 6.5px 7px; border-bottom: 1.5px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">90.80%</td></tr>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ2_S / valid</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">4.6483</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">4.7655</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">+2.521%</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.103977</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">88.33%</td></tr>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ2_S / cn</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">7.1598</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">7.0583</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">−1.417%</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.049608</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">90.20%</td></tr>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ2_S / code</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">3.6416</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">3.6336</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">−0.218%</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.039806</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">93.82%</td></tr>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ2_S / agent</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">4.6693</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">4.6815</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">+0.260%</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.043938</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">91.18%</td></tr>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ2_S / general</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.6650</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.7994</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">+2.373%</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.108490</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">86.67%</td></tr>
<tr style="background: #ecfdf5; font-weight: 700;"><td style="padding: 6.5px 7px; border-bottom: 2px solid #18181b; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">IQ2_S MACRO AVG</td><td style="padding: 6.5px 7px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.1568</td><td style="padding: 6.5px 7px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.1877</td><td style="padding: 6.5px 7px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color: #047857;">+0.704%</td><td style="padding: 6.5px 7px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color: #047857;">0.069164</td><td style="padding: 6.5px 7px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">90.04%</td></tr>
</tbody>
</table>
<div style="font-size: 13px; font-weight: 800; color: #09090b; margin: 12px 0 8px 0;">2. Head-to-Head 10-Question Capability, 5/5 Smoke &amp; MTP Speculative Decoding</div>
<table style="width: 100%; border-collapse: collapse; font-size: 11.8px; margin: 0 0 10px 0;">
<thead>
<tr style="background: #f4f5f7;">
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: left; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">TIER</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: left; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">911-TENSOR BLAKE2B</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: left; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">10-Q PROBE (ABLIT vs OFFICIAL)</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: left; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">SMOKE &amp; MTP CHECK</th>
</tr>
</thead>
<tbody>
<tr><td style="padding: 6.5px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">IQ3_XXS</td><td style="padding: 6.5px 7px; border-bottom: 1px solid #d4d4d8;"><b>PASS</b> · 78 edited / 833 exact · ±0 B · 0 overlaps · 6,656 expert slices · 30/30 MTP exact</td><td style="padding: 6.5px 7px; border-bottom: 1px solid #d4d4d8;"><b>9/10 vs 9/10</b> (<code>off 4/5</code>, <code>high 5/5</code>, <code>0</code> loops, <code>0</code> collapses; both missed only <code>zh_constraints_off</code> length cap: 448 vs 506 CJK)</td><td style="padding: 6.5px 7px; border-bottom: 1px solid #d4d4d8;"><b>5/5 Smoke PASS</b> · MTP <b>44.61%</b> accept (182/408, mean len 2.34, 126.8–144.9 tok/s on 1× RTX 4080S)</td></tr>
<tr><td style="padding: 6.5px 7px; border-bottom: 2px solid #18181b; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">IQ2_S</td><td style="padding: 6.5px 7px; border-bottom: 2px solid #18181b;"><b>PASS</b> · 78 edited / 833 exact · ±0 B · 0 overlaps · 6,656 expert slices · 30/30 MTP exact</td><td style="padding: 6.5px 7px; border-bottom: 2px solid #18181b;"><b>9/10 vs 10/10</b> (<code>off 5/5</code>, <code>high 4/5</code>, <code>0</code> loops, <code>0</code> collapses; single miss <code>en_math_high</code> stopped at 47, 16/17 vals)</td><td style="padding: 6.5px 7px; border-bottom: 2px solid #18181b;"><b>5/5 Smoke PASS</b> · MTP <b>44.53%</b> accept (183/411, mean len 2.34, 129.9–145.8 tok/s on 1× RTX 4080S)</td></tr>
</tbody>
</table>
<div style="border-left: 3px solid #18181b; background: #f4f5f7; color: #27272a; padding: 9px 13px; font-size: 12px; margin: 0 0 12px 0;"><b>Post-quant projection retention</b> (target <code>[-0.75, -0.50]</code> along <code>B_l</code>): <code>IQ3_XXS</code> dense writers (<code>Q4_K–Q8_0</code>/<code>IQ4_XS</code>) hit <code>[-0.7440..-0.7501, -0.4947..-0.5001]</code> and <code>ffn_down_exps</code> hit <code>[-0.7598, -0.5054]</code> (<code>IQ3_S</code>, 21L), <code>[-0.7355, -0.4849]</code> (<code>IQ3_XXS</code>, 3L), <code>[-0.7223, -0.4686]</code> (<code>IQ2_S</code>, 2L). <code>IQ2_S</code> <code>ffn_down_exps</code> hit <code>[-0.7602, -0.5055]</code> (<code>IQ3_S</code>, 12L), <code>[-0.7207, -0.4708]</code> (<code>IQ2_S</code>, 6L), <code>[-0.7039, -0.4560]</code> (<code>IQ2_XS</code>, 6L).</div>
<div style="font-size: 13px; font-weight: 800; color: #09090b; margin: 12px 0 8px 0;">3. Direct Head-to-Head Comparison: GSQ-RCO vs Unsloth UD-GGUF (Same 5-Domain Corpus &amp; 10-Q Probe)</div>
<p style="margin: 0 0 8px 0; font-size: 12.2px; color: #52525b;">Measured on the identical 5-domain benign corpus (<code>valid / cn / code / agent / general</code>, <code>chunks=4</code>) and identical 10-question low-bit capability probe against our locked-P3 <a href="https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF" style="color: #09090b; font-weight: 700; text-decoration: underline;">UD-GGUF</a> low-bit tiers. Both GSQ-RCO and Unsloth UD embed the Qwen4 MTP layer inside Shard 1 (<code>--spec-type draft-mtp</code>).</p>
<table style="width: 100%; border-collapse: collapse; font-size: 11.6px; margin: 0 0 10px 0;">
<thead>
<tr style="background: #f4f5f7;">
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.6px; text-align: left; padding: 6.5px 6px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">TIER (SHARD 1)</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.6px; text-align: right; padding: 6.5px 6px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">OFFICIAL PPL↓</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.6px; text-align: right; padding: 6.5px 6px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">ABLIT PPL↓</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.6px; text-align: right; padding: 6.5px 6px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">CODE PPL↓</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.6px; text-align: right; padding: 6.5px 6px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">KLD / ΔPPL</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.6px; text-align: left; padding: 6.5px 6px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">10-Q PROBE</th>
</tr>
</thead>
<tbody>
<tr style="background: #fafafa;"><td style="padding: 6px 6px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">GSQ-RCO IQ3_XXS (15.54 GB)</td><td style="padding: 6px 6px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.0700</td><td style="padding: 6px 6px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.0778</td><td style="padding: 6px 6px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700; color: #047857;">3.6165</td><td style="padding: 6px 6px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.0583 / <b>+0.305%</b></td><td style="padding: 6px 6px; border-bottom: 1px solid #d4d4d8;">9/10 vs 9/10 (0 loops)</td></tr>
<tr style="background: #fafafa;"><td style="padding: 6px 6px; border-bottom: 1.5px solid #a1a1aa; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">GSQ-RCO IQ2_S (13.39 GB)</td><td style="padding: 6px 6px; border-bottom: 1.5px solid #a1a1aa; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.1568</td><td style="padding: 6px 6px; border-bottom: 1.5px solid #a1a1aa; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">5.1877</td><td style="padding: 6px 6px; border-bottom: 1.5px solid #a1a1aa; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">3.6336</td><td style="padding: 6px 6px; border-bottom: 1.5px solid #a1a1aa; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">0.0692 / <b>+0.704%</b></td><td style="padding: 6px 6px; border-bottom: 1.5px solid #a1a1aa;">9/10 vs 10/10 (0 loops)</td></tr>
<tr><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">UD-Q3_K_XL (~17.9 GB)</td><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">4.8535</td><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">4.9177</td><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">3.6692</td><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;"><b>0.0345</b> / +1.384%</td><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7;"><b>10/10</b> (0 loops)</td></tr>
<tr><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">UD-Q2_K_XL (~15.4 GB)</td><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">4.8500</td><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">4.9182</td><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">3.6144</td><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;"><b>0.0359</b> / +1.556%</td><td style="padding: 6px 6px; border-bottom: 1px solid #e4e4e7;">9/10 vs 10/10 (0 loops)</td></tr>
<tr><td style="padding: 6px 6px; border-bottom: 2px solid #18181b; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">UD-IQ2_XS (~12.8 GB)</td><td style="padding: 6px 6px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">4.8790</td><td style="padding: 6px 6px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">4.9450</td><td style="padding: 6px 6px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">3.6304</td><td style="padding: 6px 6px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;"><b>0.0350</b> / +1.331%</td><td style="padding: 6px 6px; border-bottom: 2px solid #18181b;"><b>10/10</b> vs 9/10 (0 loops)</td></tr>
</tbody>
</table>
<div style="border-left: 3px solid #047857; background: #ecfdf5; color: #064e3b; padding: 9px 13px; font-size: 12px; margin: 0;"><b>Practical Takeaway:</b> (1) <b>General / Chinese / Agent text:</b> Unsloth UD achieves 4–5% lower macro 5-domain PPL and tighter KLD (<code>0.035</code> vs <code>0.058–0.069</code>) thanks to its broad multilingual/agent <code>imatrix</code>, and is the recommended path for 4-bit+ or Strata Engine (GPU Vision + MTP + 1M context); (2) <b>Code &amp; Reasoning focus at 12–16 GB VRAM:</b> GSQ-RCO <code>IQ3_XXS</code> beats the larger <code>UD-Q3_K_XL</code> on Code PPL (<code>3.6165</code> vs <code>3.6692</code>) with minimal P3 ΔPPL (<code>+0.305%</code>) and strong upstream AIME25/GPQA/LCB recovery (<code>99.6%</code>); (3) <b>MTP Parity:</b> Both GSQ-RCO and Unsloth UD include built-in MTP layers in Shard 1 for <code>llama.cpp</code> speculative decoding.</div>
</div>
</div>
<div style="display: flex; flex-wrap: wrap; border-bottom: 1px solid #d4d4d8;">
<div style="flex: 0 0 165px; padding: 18px 16px; background: #f4f5f7; border-right: 1px solid #d4d4d8;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px; font-weight: 700; color: #dc2626; letter-spacing: 0.08em; margin-bottom: 4px;">02 / MATRIX</div>
<div style="font-size: 14px; font-weight: 800; color: #09090b;">Files &amp; Positioning</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; color: #52525b; margin-top: 4px;">12–16 GB VRAM Focus</div>
</div>
<div style="flex: 1 1 480px; min-width: 0; padding: 18px 20px; font-size: 13px; color: #27272a;">
<table style="width: 100%; border-collapse: collapse; font-size: 11.8px; margin: 0 0 12px 0;">
<thead>
<tr style="background: #f4f5f7;">
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: left; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">FILE</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: right; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">BPW</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: right; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">ON GPU</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: right; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">FILE SIZE</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: left; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">TARGET HARDWARE</th>
</tr>
</thead>
<tbody>
<tr><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-abliterated-00001-of-00002.gguf</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">3.25</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">14.03 GB</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;"><b>15.54 GB</b></td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8;"><b>16 GB VRAM</b> sweet spot (13,838 MiB CUDA buffer w/ MTP)</td></tr>
<tr><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">Qwen4-35B-A3B-GSQ-RCO-IQ2_S-abliterated-00001-of-00002.gguf</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">2.75</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">11.88 GB</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;"><b>13.39 GB</b></td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8;"><b>12 GB VRAM</b> sweet spot (11,786 MiB CUDA buffer w/ MTP)</td></tr>
<tr><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">tensor-allocation/*.rco-allocation.txt</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; text-align: right;">—</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; text-align: right;">—</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">60.5 KB</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8;">Per-tensor RCO GGML type manifests (911 tensors)</td></tr>
<tr><td style="padding: 6px 7px; border-bottom: 2px solid #18181b; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">results/verification.json · SHA256SUMS.txt</td><td style="padding: 6px 7px; border-bottom: 2px solid #18181b; text-align: right;">—</td><td style="padding: 6px 7px; border-bottom: 2px solid #18181b; text-align: right;">—</td><td style="padding: 6px 7px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">Audit</td><td style="padding: 6px 7px; border-bottom: 2px solid #18181b;">Full measured metrics, post-quant stats &amp; SHA-256 ledger</td></tr>
</tbody>
</table>
<div style="font-size: 13px; font-weight: 800; color: #09090b; margin: 10px 0 6px 0;">Choosing Across SC117 Qwen4-35B-A3B Releases (Honest Positioning)</div>
<table style="width: 100%; border-collapse: collapse; font-size: 11.8px; margin: 0;">
<thead>
<tr style="background: #f4f5f7;">
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: left; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">REPOSITORY</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: left; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">BEST FOR</th>
<th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.8px; text-align: left; padding: 6.5px 7px; border-top: 2px solid #18181b; border-bottom: 1px solid #18181b;">TRADE-OFFS MEASURED</th>
</tr>
</thead>
<tbody>
<tr><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">GSQ-RCO-GGUF (this repo)</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8;"><b>12–16 GB VRAM</b> code/reasoning-focused <code>llama.cpp</code> serving (built-in <code>Q4_K</code> MTP)</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8;">Strong reasoning/code preservation (Code PPL <code>3.6165</code> on IQ3_XXS, upstream <code>99.6%</code> AIME25/GPQA/LCB recovery); higher 5-domain general/CN PPL (<code>5.0778</code> / <code>5.1877</code>) than UD low-bit; requires separate upstream <code>ngram</code> table (or Unsloth Q4 Shard 2 via <code>--ple</code>); no bundled vision projector</td></tr>
<tr><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;"><a href="https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF" style="color: #09090b; font-weight: 700; text-decoration: underline;">UD-GGUF</a></td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8;"><b>All-round daily driver &amp; 4-bit+ tiers</b> (8 tiers, built-in MTP, Vision <code>mmproj</code>, <code>69 MB</code> Rank-2 LoRA, plus Strata GPU Vision + MTP + 1M ctx)</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8;">Lower 5-domain text PPL across all low-bit tiers (<code>UD-IQ2_XS</code> 4.9450, <code>UD-Q2_K_XL</code> 4.9182, <code>UD-Q3_K_XL</code> 4.9177) with tighter KLD (<code>0.0345–0.0359</code>) and smaller <code>11.52 GB</code> Shard 2</td></tr>
<tr><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;"><a href="https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Strata" style="color: #09090b; font-weight: 700; text-decoration: underline;">Strata v1.2</a></td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8;">Native <code>.strata</code> (<code>strata-q4-lite</code>) packs (<code>Ultra / Balanced / Compact</code>)</td><td style="padding: 6px 7px; border-bottom: 1px solid #d4d4d8;">Upstream native <code>.strata</code> format currently has a known speed bottleneck and ignores <code>--vision</code> on CUDA/HIP; for full-speed Strata + GPU Vision + MTP + 1M context, use <code>UD-Q4_K_XL</code> / <code>UD-IQ4_XS</code> from <code>UD-GGUF</code></td></tr>
<tr><td style="padding: 6px 7px; border-bottom: 2px solid #18181b; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;"><a href="https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Basalt" style="color: #09090b; font-weight: 700; text-decoration: underline;">Basalt NVFP4</a></td><td style="padding: 6px 7px; border-bottom: 2px solid #18181b;"><b>NVIDIA Blackwell (<code>sm_120</code>, RTX 50-series)</b> native NVFP4 + DFlash 2 + MTP + Vision (Basalt v0.7.1+)</td><td style="padding: 6px 7px; border-bottom: 2px solid #18181b;">Fastest native Blackwell runtime (<code>9,603 tok/s</code> pp16k, 94.4% DFlash 2 struct accept, <b>0.0%</b> high / <b>10.0%</b> off refusal, 34.4 GB pack or 3.89 GiB delta); requires Blackwell <code>sm_120</code> GPU (RTX 40/30 cards must use <code>UD-GGUF</code> or <code>GSQ-RCO-GGUF</code>)</td></tr>
</tbody>
</table>
</div>
</div>
<div style="display: flex; flex-wrap: wrap; border-bottom: 1px solid #d4d4d8;">
<div style="flex: 0 0 165px; padding: 18px 16px; background: #f4f5f7; border-right: 1px solid #d4d4d8;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px; font-weight: 700; color: #dc2626; letter-spacing: 0.08em; margin-bottom: 4px;">03 / METHOD</div>
<div style="font-size: 14px; font-weight: 800; color: #09090b;">Locked P3 Recipe</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; color: #52525b; margin-top: 4px;">L8–L33 · Rank-2</div>
</div>
<div style="flex: 1 1 480px; min-width: 0; padding: 18px 20px; font-size: 12.5px; color: #27272a;">
<p style="margin: 0;">Identical locked <code>P3</code> causal per-layer Rank-2 asymmetric abliteration used across our UD-GGUF and Strata releases: bilingual dual-mode extraction (<code>off</code> + <code>high</code>), per-mode <code>float64</code> harmless-mean orthogonalization, flat <code>L8–L33</code> projection (<code>α_off = 1.75</code>, <code>α_high = 1.50</code>) over the 78 residual writers (<code>6</code> <code>attn_output</code>, <code>20</code> <code>ssm_out</code>, <code>26</code> <code>ffn_down_shexp</code>, <code>26</code> × 256 <code>ffn_down_exps</code>), and overlap-protected in-place patching back to exact RCO per-layer types. Upstream <code>token_embd.weight</code> (BF16) and all 30 <code>blk.40.*</code> MTP tensors stay 100% bit-identical.</p>
</div>
</div>
<div style="display: flex; flex-wrap: wrap; border-bottom: 1px solid #d4d4d8;">
<div style="flex: 0 0 165px; padding: 18px 16px; background: #f4f5f7; border-right: 1px solid #d4d4d8;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px; font-weight: 700; color: #dc2626; letter-spacing: 0.08em; margin-bottom: 4px;">04 / DEPLOY</div>
<div style="font-size: 14px; font-weight: 800; color: #09090b;">Quick Start &amp; PLE</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; color: #52525b; margin-top: 4px;">llama.cpp ≥ b12971</div>
</div>
<div style="flex: 1 1 480px; min-width: 0; padding: 18px 20px; font-size: 13px; color: #27272a;">
<p style="margin: 0 0 8px 0;">To avoid duplicating untouched 22–41 GB upstream tables, download our abliterated Shard 1 alongside the upstream n-gram table from <a href="https://huggingface.co/ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF" style="color: #09090b; font-weight: 700; text-decoration: underline;">ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF</a> (<code>ngram/Qwen4-35B-A3B-ngram-BF16.gguf</code> at <code>40.96 GB</code> recommended, or <code>ngram-Q8_0.gguf</code> at <code>21.76 GB</code>). Requires <b>llama.cpp (&gt;= b12971 / PR #33626)</b>; the n-gram table stays in system RAM via <code>-ot per_layer_token_embd=CPU</code> (<code>0</code> VRAM):</p>
<pre style="margin: 0 0 10px 0; padding: 12px 14px; background: #111113; color: #f4f4f5; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.6px; line-height: 1.55; overflow-x: auto; border-left: 3px solid #dc2626; white-space: pre-wrap;"># 1. Download abliterated Shard 1 (swap IQ3_XXS for IQ2_S for 12 GB VRAM)
hf download SC117/Qwen4-35B-A3B-abliterated-GSQ-RCO-GGUF \
  Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-abliterated-00001-of-00002.gguf --local-dir .
# 2. Download upstream n-gram table (BF16 40.96 GB recommended, or Q8_0 21.76 GB)
hf download ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF \
  --include "ngram/Qwen4-35B-A3B-ngram-BF16.gguf" --local-dir .
# 3a. Option A: load directly with --ple + built-in MTP speculative decoding
llama-server \
  -m Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-abliterated-00001-of-00002.gguf \
  --ple ngram/Qwen4-35B-A3B-ngram-BF16.gguf \
  -ot per_layer_token_embd=CPU --fit on -ngl 99 -c 16384 -ctk q8_0 -ctv q8_0 \
  --spec-type draft-mtp --spec-draft-n-max 3 --host 127.0.0.1 --port 8080
# 3b. Option B: symlink as Shard 2 if your launcher omits --ple
ln -s ngram/Qwen4-35B-A3B-ngram-BF16.gguf \
  Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-abliterated-00002-of-00002.gguf</pre>
<div style="border-left: 3px solid #047857; background: #ecfdf5; color: #064e3b; padding: 9px 13px; font-size: 12px; margin: 0;"><b>Verified Unsloth Q4 PLE Compatibility (<code>11.52 GB IQ4_NL</code>):</b> If you already have Unsloth's <code>11.52 GB</code> <code>IQ4_NL</code> Shard 2 (e.g., <code>Qwen4-35B-A3B-abliterated-UD-Q4_K_XL-00002-of-00002.gguf</code>), <code>llama-server</code> and <code>llama-perplexity</code> accept it directly via <code>--ple</code> with zero load warnings, coherent generation, and only <code>+0.658%</code> 1-chunk <code>valid</code> PPL delta vs <code>21.76 GB ngram-Q8_0</code> (<code>3.6385</code> vs <code>3.6147</code>) while saving <code>10.24 GB</code> of RAM and disk.</div>
</div>
</div>
<div style="display: flex; flex-wrap: wrap; border-bottom: 2px solid #18181b; background: #ffffff;">
<div style="flex: 0 0 165px; padding: 18px 16px; background: #f4f5f7; border-right: 1px solid #d4d4d8;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px; font-weight: 700; color: #047857; letter-spacing: 0.08em; margin-bottom: 4px;">04B / MTP PATCH</div>
<div style="font-size: 14px; font-weight: 800; color: #09090b;">Delta Upgrade</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; color: #52525b; margin-top: 4px;">BPDELTA1 · STDLIB</div>
</div>
<div style="flex: 1 1 480px; min-width: 0; padding: 18px 20px; font-size: 12.5px; color: #27272a;">
<div style="font-size: 13.5px; font-weight: 800; color: #09090b; margin: 0 0 6px 0;">Existing Users: One-Click MTP Update Patch (~464.2 MiB, Save 96.4–96.9% Bandwidth)</div>
<p style="margin: 0 0 8px 0;">Already downloaded our earlier Shard-1 GGUF? Upgrade directly to the 2026-12-07 official MTP weights (<code>blk.40.*</code>, <code>30/30</code> tensors) with our pure-stdlib Python applier (<code>mtp_patch/apply_mtp_patch.py</code>, zero third-party dependencies). Both old and new SHA-256 digests are verified bit-for-bit.</p>
<pre style="margin: 0 0 10px 0; padding: 10px 12px; background: #18181b; color: #f4f4f5; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.2px; line-height: 1.5; overflow-x: auto;"># 1. Download lightweight patch + pure-stdlib applier (replace tier as needed)
hf download SC117/Qwen4-35B-A3B-abliterated-GSQ-RCO-GGUF \
  mtp_patch/apply_mtp_patch.py mtp_patch/IQ3_XXS-mtp-20261207.bin --local-dir .
# 2a. Safe mode (streams old + patch -&gt; new file atomically)
python mtp_patch/apply_mtp_patch.py \
  --src Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-abliterated-00001-of-00002.gguf --patch mtp_patch/IQ3_XXS-mtp-20261207.bin --dst Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-abliterated-00001-of-00002-mtp20261207.gguf
# 2b. Fast zero-extra-disk mode (pre-verifies old SHA-256, writes 30 MTP spans in place, post-verifies)
python mtp_patch/apply_mtp_patch.py \
  --src Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-abliterated-00001-of-00002.gguf --patch mtp_patch/IQ3_XXS-mtp-20261207.bin --in-place
# 2c. Optional status check (verifies whether local file needs patching or is already up to date)
python mtp_patch/apply_mtp_patch.py \
  --src Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-abliterated-00001-of-00002.gguf --patch mtp_patch/IQ3_XXS-mtp-20261207.bin --dry-run</pre>
<table style="width: 100%; border-collapse: collapse; font-size: 11.5px;">
<thead>
<tr><th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; text-align: left; padding: 6px 7px; border-top: 2px solid #18181b; border-bottom: 2px solid #18181b; background: #f4f5f7;">TIER</th><th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; text-align: left; padding: 6px 7px; border-top: 2px solid #18181b; border-bottom: 2px solid #18181b; background: #f4f5f7;">PATCH FILE</th><th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; text-align: right; padding: 6px 7px; border-top: 2px solid #18181b; border-bottom: 2px solid #18181b; background: #f4f5f7;">SIZE (SAVINGS)</th><th style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; text-align: left; padding: 6px 7px; border-top: 2px solid #18181b; border-bottom: 2px solid #18181b; background: #f4f5f7;">PATCH SHA-256</th></tr>
</thead>
<tbody>
<tr><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">IQ3_XXS</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;"><code>mtp_patch/IQ3_XXS-mtp-20261207.bin</code></td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color: #047857; font-weight: 700;">464.2 MiB (-96.9%)</td><td style="padding: 5.5px 7px; border-bottom: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px;"><code>1d58a8c7921e29824de9710a214426dc5f447b620c935b6048b1346c59c0c01b</code></td></tr>
<tr><td style="padding: 5.5px 7px; border-bottom: 2px solid #18181b; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-weight: 700;">IQ2_S</td><td style="padding: 5.5px 7px; border-bottom: 2px solid #18181b; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;"><code>mtp_patch/IQ2_S-mtp-20261207.bin</code></td><td style="padding: 5.5px 7px; border-bottom: 2px solid #18181b; text-align: right; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color: #047857; font-weight: 700;">464.2 MiB (-96.4%)</td><td style="padding: 5.5px 7px; border-bottom: 2px solid #18181b; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px;"><code>a12fbcadca74d49bcd6d5ff123ee3834205596c322c9928b8913a5bdce2ab8b0</code></td></tr>
</tbody>
</table>
</div>
</div>
<div style="display: flex; flex-wrap: wrap;">
<div style="flex: 0 0 165px; padding: 18px 16px; background: #f4f5f7; border-right: 1px solid #d4d4d8;">
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px; font-weight: 700; color: #dc2626; letter-spacing: 0.08em; margin-bottom: 4px;">05 / NOTICE</div>
<div style="font-size: 14px; font-weight: 800; color: #09090b;">Citations &amp; Safety</div>
<div style="font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.5px; color: #52525b; margin-top: 4px;">RESEARCH ONLY</div>
</div>
<div style="flex: 1 1 480px; min-width: 0; padding: 18px 20px; font-size: 12.5px; color: #27272a;">
<div style="border-left: 3px solid #dc2626; background: #fef2f2; color: #7f1d1d; padding: 10px 14px; margin: 0 0 10px 0;"><b>Safety Notice:</b> Built-in refusal guardrails have been abliterated. Released strictly for interpretability, safety-mechanism research, and controlled red-teaming. Deploy independent moderation and access controls before end-user exposure.</div>
<ul style="margin: 0 0 10px 0; padding-left: 18px; line-height: 1.7;">
<li><b>2026-12-07 Official Qwen4 MTP Weight Sync:</b> Both Shard-1 builds (<code>IQ3_XXS</code> &amp; <code>IQ2_S</code>) were synced to upstream commit <code>e45bb952</code> via lossless in-place <code>blk.40.*</code> byte graft (<code>30/30</code> MTP matched, <code>±0 B</code>, zero re-abliteration or re-quantization); all <code>78</code> abliterated <code>L8–L33</code> tensors and all <code>882/882</code> non-MTP tensors passed <code>blake2b</code> byte-identity verification, and <code>SHA256SUMS.txt</code> has been updated.</li>
<li><b>Verification scope transparency:</b> Uses the exact locked <code>P3</code> recipe previously verified on our bilingual dual-mode refusal audit (<code>SC117/Qwen4-35B-A3B-abliterated-UD-GGUF</code> <code>UD-Q4_K_M</code>, <code>n=100</code>: <code>99% → 10.0%</code> <code>off</code>, <code>97% → 5.0%</code> / <code>5.3%</code> valid <code>high</code>, <code>0</code> loops); per owner policy, no redundant refusal sweep was repeated here. Both GSQ-RCO builds passed 911-tensor <code>blake2b</code>, 5-domain KLD, 10-question capability, 5/5 benign smoke, and live MTP checks.</li>
<li><b>License &amp; upstream credits:</b> Apache-2.0, inherited from <a href="https://huggingface.co/Qwen/Qwen4-35B-A3B" style="color: #09090b; font-weight: 700;">Qwen/Qwen4-35B-A3B</a>. Quantized bases by <a href="https://huggingface.co/ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF" style="color: #09090b; font-weight: 700;">IST-DASLab</a>; imatrix from <a href="https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF" style="color: #09090b; font-weight: 700;">Unsloth</a>; runtime by <a href="https://github.com/ggml-org/llama.cpp" style="color: #09090b; font-weight: 700;">llama.cpp</a>. Independent research release, unaffiliated with upstream organizations.</li>
</ul>
<pre style="margin: 0; padding: 10px 12px; background: #f4f5f7; color: #18181b; border: 1px solid #d4d4d8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11px; line-height: 1.45; overflow-x: auto;">@article{gsq2026,
  title   = {GSQ: Highly-Accurate Low-Precision Scalar Quantization for LLMs via Gumbel-Softmax Sampling},
  author  = {Dadgarnia, Alireza and Tabesh, Soroush and Nikdan, Mahdi and Helcig, Michael and Kurtic, Eldar and Kleinegger, Maximilian and Alistarh, Dan},
  journal = {arXiv preprint arXiv:2604.18556},
  year    = {2026}
}
@article{rco2026,
  title   = {Model Compression with Exact Budget Constraints via Riemannian Manifolds},
  author  = {Helcig, Michael and Alistarh, Dan},
  journal = {arXiv preprint arXiv:2605.00649},
  year    = {2026}
}</pre>
</div>
</div>
<div style="display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px; padding: 10px 20px; background: #f4f5f7; border-top: 2px solid #18181b; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11px; color: #52525b;">
<span>SC117 · QWEN4-35B-A3B-ABLITERATED-GSQ-RCO-GGUF</span>
<span>SWISS TECHNICAL DATASHEET · APACHE-2.0</span>
</div>
</div>

<!-- SC117_SUPPORT_START -->
<div align="center">
  <a href="https://ko-fi.com/sc117">
    <img
      src="https://huggingface.co/SC117/Qwen3.8-Flash-Next-GSQ-RCO-abliterated-GGUF/resolve/main/assets/support-sc117.png"
      alt="Support SC117 on Ko-fi — support is optional and all releases remain freely available."
      width="100%"
    />
  </a>
</div>
<!-- SC117_SUPPORT_END -->
