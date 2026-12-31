"""キャラLoRAの学習データ生成と学習（Mac実機用CLI）。

使い方:
  python -m backend.app.lora_train dataset --work-id <id> --out <dir>
  python -m backend.app.lora_train train --dataset <dir> --out <dir>

学習画像は自前生成の設定画をIP-Adapter参照にして作る。既存作品の
画像は学習しない。商用化・配布・公開前提なし（個人利用）。

既定では全キャラ分を1つのLoRAに学習する。--character を指定すると
そのキャラだけのLoRAを学習する（単一LoRAではトリガーの弁別が弱く
特徴が混ざったため、キャラ別LoRAが本命）。生成側は
MANGA_LORA_PATH / MANGA_LORA_PATHS（名前:path,名前:path）/
MANGA_LORA_WEIGHT / MANGA_LORA_TRIGGERS で読み込む。
"""
import argparse
import json
import os
import random
import resource
import sqlite3
import time
from pathlib import Path

from backend.app import character_lora, consistency, image_generate


def load_designs(db_path, work_id):
    con = sqlite3.connect(str(db_path))
    row = con.execute(
        "select scenario_json from works where id = ?", (work_id,)).fetchone()
    if row is None:
        raise ValueError("workが見つかりません: {}".format(work_id))
    scenario = json.loads(row[0] or "{}")
    designs = [d for d in scenario.get("character_designs") or []
               if isinstance(d, dict) and d.get("name")]
    if not designs:
        raise ValueError("character_designsがありません")
    return designs


def fixed_block_for(design):
    block = consistency.build_character_block(design)
    text = consistency.strong_hair_tone_text(
        consistency.monochrome_tone_text(block["prompt_block"]))
    return image_generate._compact_block(text), block


def generate_dataset(args):
    import torch
    from diffusers import StableDiffusionXLPipeline
    from PIL import Image as PILImage
    from transformers import CLIPVisionModelWithProjection

    environ = dict(os.environ)
    environ.setdefault("HF_HUB_OFFLINE", "1")
    designs = load_designs(args.db, args.work_id)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    model_path = environ.get(
        "MANGA_IMAGE_MODEL",
        "/Users/an/workspace/ComfyUI/models/checkpoints/"
        "illustriousXL_v01.safetensors")
    device, dtype = image_generate._device_and_dtype(torch)
    ip_config = image_generate.ip_adapter_config({
        "MANGA_IP_ADAPTER_PATH": environ.get(
            "MANGA_IP_ADAPTER_PATH",
            "/Users/an/workspace/models/ip-adapter/"
            "ip-adapter-plus_sdxl_vit-h.safetensors"),
        "MANGA_IP_ADAPTER_ENCODER": environ.get(
            "MANGA_IP_ADAPTER_ENCODER",
            "/Users/an/workspace/models/ip-adapter/image_encoder"),
        "MANGA_IP_ADAPTER_SCALE": str(args.ip_scale),
    })
    encoder = CLIPVisionModelWithProjection.from_pretrained(
        ip_config["encoder_path"], torch_dtype=dtype)
    pipeline = image_generate.load_image_pipeline(
        model_path, dtype, StableDiffusionXLPipeline, image_encoder=encoder)
    pipeline.to(device)
    image_generate.enable_vae_tiling(pipeline)
    image_generate.attach_ip_adapter(pipeline, ip_config, dtype)

    items = []
    started = time.time()
    try:
        for design in designs:
            name = str(design["name"])
            name_en = str(design.get("name_en") or name)
            trigger = character_lora.trigger_token(name_en)
            block_text, block = fixed_block_for(design)
            caption = character_lora.lora_caption(name_en, block_text)
            reference = PILImage.open(design["reference_image"]).convert("RGB")
            reference = image_generate.emphasize_reference_tone(
                image_generate.crop_reference_image(reference),
                block.get("hair_tone"))
            negative = (image_generate.NEGATIVE_PROMPT + ", "
                        + image_generate.reference_negative(design))
            char_dir = out_dir / name_en
            char_dir.mkdir(exist_ok=True)
            for index in range(args.per_character):
                variation = character_lora.VARIATIONS[
                    index % len(character_lora.VARIATIONS)]
                prompt = character_lora.variation_prompt(block_text, variation)
                best = None
                # 崩れた画像を学習すると崩れを覚える。低得点なら1回だけ
                # seedを変えて作り直し、良い方を採用する。
                for attempt in range(2):
                    seed = args.seed + index * 7919 + attempt * 100003 \
                        + len(items) * 104729
                    generator = torch.Generator(device=device).manual_seed(seed)
                    image = pipeline(
                        prompt=prompt, negative_prompt=negative,
                        ip_adapter_image=reference,
                        width=832, height=1024,
                        num_inference_steps=args.steps,
                        guidance_scale=7.0, generator=generator,
                    ).images[0]
                    image = image_generate.apply_monochrome_finish(image)
                    scored = image_generate.score_candidate_image(
                        image, expected_count=1,
                        composition="medium_shot", prompt=prompt)
                    if best is None or scored["score"] > best[0]["score"]:
                        best = (scored, image, seed)
                    if scored["score"] >= 70:
                        break
                path = char_dir / "{:02d}.png".format(index)
                best[1].save(path)
                items.append({
                    "image": str(path), "caption": caption,
                    "character": name, "name_en": name_en,
                    "trigger": trigger, "variation": variation,
                    "seed": best[2], "score": best[0]["score"],
                    "warnings": best[0]["warnings"],
                })
                print(json.dumps({
                    "character": name, "index": index,
                    "score": round(best[0]["score"], 1),
                    "elapsed_sec": round(time.time() - started),
                }, ensure_ascii=False), flush=True)
    finally:
        del pipeline
    manifest = {
        "work_id": args.work_id, "items": items,
        "triggers": {item["character"]: item["trigger"] for item in items},
        "elapsed_sec": round(time.time() - started, 1),
        "note": "自前生成画像のみ。既存作品は学習しない。"
                "商用化・配布・公開前提なし。",
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1))
    print(json.dumps({"count": len(items),
                      "elapsed_sec": manifest["elapsed_sec"],
                      "triggers": manifest["triggers"]},
                     ensure_ascii=False))
    return manifest


def _encode_captions(pipeline, captions, device, torch):
    """SDXLの2つのテキストエンコーダでキャプションを埋め込む。"""
    embeds_list, pooled_list = [], []
    for caption in captions:
        embeds_parts = []
        pooled = None
        for tokenizer, encoder in (
                (pipeline.tokenizer, pipeline.text_encoder),
                (pipeline.tokenizer_2, pipeline.text_encoder_2)):
            tokens = tokenizer(
                caption, padding="max_length",
                max_length=tokenizer.model_max_length,
                truncation=True, return_tensors="pt").input_ids.to(device)
            with torch.no_grad():
                output = encoder(tokens, output_hidden_states=True)
            embeds_parts.append(output.hidden_states[-2])
            pooled = output[0]
        embeds_list.append(torch.cat(embeds_parts, dim=-1))
        pooled_list.append(pooled)
    return embeds_list, pooled_list


def save_lora(unet, out_dir, text_encoder=None, text_encoder_2=None):
    """diffusers形式で保存（生成側 load_lora_weights で読める）。"""
    from diffusers import StableDiffusionXLPipeline
    from diffusers.utils import convert_state_dict_to_diffusers
    from peft.utils import get_peft_model_state_dict
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    state = convert_state_dict_to_diffusers(
        get_peft_model_state_dict(unet))
    kwargs = {"unet_lora_layers": state, "safe_serialization": True}
    if text_encoder is not None:
        kwargs["text_encoder_lora_layers"] = convert_state_dict_to_diffusers(
            get_peft_model_state_dict(text_encoder))
    if text_encoder_2 is not None:
        kwargs["text_encoder_2_lora_layers"] = \
            convert_state_dict_to_diffusers(
                get_peft_model_state_dict(text_encoder_2))
    StableDiffusionXLPipeline.save_lora_weights(str(out_dir), **kwargs)


def _encode_caption_live(pipeline_parts, caption, device, torch):
    """学習中のテキストエンコーダで1件分を埋め込む（勾配あり）。"""
    tokenizers, encoders = pipeline_parts
    embeds_parts = []
    pooled = None
    for tokenizer, encoder in zip(tokenizers, encoders):
        tokens = tokenizer(
            caption, padding="max_length",
            max_length=tokenizer.model_max_length,
            truncation=True, return_tensors="pt").input_ids.to(device)
        output = encoder(tokens, output_hidden_states=True)
        embeds_parts.append(output.hidden_states[-2])
        pooled = output[0]
    return torch.cat(embeds_parts, dim=-1), pooled


def select_items(items, character=""):
    """学習対象を選ぶ。character指定時はそのキャラ（名前/name_en）だけ。"""
    if not character:
        return list(items)
    selected = [item for item in items
                if character in (item.get("character"), item.get("name_en"))]
    if not selected:
        raise ValueError("指定キャラの学習画像がありません: {}".format(character))
    return selected


def train_lora(args):
    import torch
    import torch.nn.functional as F
    from diffusers import DDPMScheduler, StableDiffusionXLPipeline
    from peft import LoraConfig
    from PIL import Image as PILImage
    from torchvision import transforms

    environ = dict(os.environ)
    environ.setdefault("HF_HUB_OFFLINE", "1")
    dataset_dir = Path(args.dataset)
    manifest = json.loads((dataset_dir / "manifest.json").read_text())
    items = select_items(manifest["items"], getattr(args, "character", ""))
    # 崩れた学習画像は崩れを覚えるため、候補採点50未満は除外する
    # （除外後20枚を割る場合は元のまま使う）。
    # キャラ別学習は24枚前後。低得点除外で20枚を割る場合は元のまま使う。
    filtered = [item for item in items if item.get("score", 100) >= 50]
    if len(filtered) >= 20:
        items = filtered
    if len(items) < 12:
        raise ValueError("学習画像が12枚未満です: {}".format(len(items)))
    model_path = environ.get(
        "MANGA_IMAGE_MODEL",
        "/Users/an/workspace/ComfyUI/models/checkpoints/"
        "illustriousXL_v01.safetensors")
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    # MPS学習はfp16だと勾配が不安定なためfp32で回す（メモリ実測込み）。
    dtype = torch.float32
    pipeline = StableDiffusionXLPipeline.from_single_file(
        model_path, torch_dtype=dtype)
    pipeline.to(device)

    resolution = args.resolution
    to_tensor = transforms.Compose([
        transforms.Resize(resolution),
        transforms.CenterCrop(resolution),
        transforms.ToTensor(),
        transforms.Normalize([0.5], [0.5]),
    ])
    latents = []
    with torch.no_grad():
        for item in items:
            image = PILImage.open(item["image"]).convert("RGB")
            # 顔は上部にあるため上寄せで切り抜く。
            side = min(image.size)
            image = image.crop((0, 0, side, side)) \
                if image.height > image.width else image
            tensor = to_tensor(image).unsqueeze(0).to(device, dtype)
            latent = pipeline.vae.encode(tensor).latent_dist.sample()
            latents.append((latent * pipeline.vae.config.scaling_factor)
                           .detach().cpu())
    captions = [item["caption"] for item in items]
    train_te = bool(getattr(args, "train_text_encoder", False))
    if train_te:
        # トリガー弁別強化のためテキストエンコーダにもLoRAを入れる。
        # 埋め込みは事前計算できず毎ステップ符号化する（遅くなる）。
        embeds = pooled = None
    else:
        embeds, pooled = _encode_captions(pipeline, captions, device, torch)
        embeds = [e.detach().cpu() for e in embeds]
        pooled = [p.detach().cpu() for p in pooled]
    unet = pipeline.unet
    scheduler = DDPMScheduler.from_config(pipeline.scheduler.config)
    tokenizers = encoders = None
    if train_te:
        tokenizers = (pipeline.tokenizer, pipeline.tokenizer_2)
        encoders = (pipeline.text_encoder, pipeline.text_encoder_2)
    # UNet（と学習時はテキストエンコーダ）以外は解放する。
    del pipeline
    if device == "mps":
        torch.mps.empty_cache()

    unet.requires_grad_(False)
    unet.add_adapter(LoraConfig(
        r=args.rank, lora_alpha=args.rank, init_lora_weights="gaussian",
        target_modules=["to_k", "to_q", "to_v", "to_out.0"]))
    unet.enable_gradient_checkpointing()
    unet.train()
    trainable = [p for p in unet.parameters() if p.requires_grad]
    param_groups = [{"params": trainable, "lr": args.lr}]
    if train_te:
        te_trainable = []
        for encoder in encoders:
            encoder.requires_grad_(False)
            encoder.add_adapter(LoraConfig(
                r=args.rank, lora_alpha=args.rank,
                init_lora_weights="gaussian",
                target_modules=["q_proj", "k_proj", "v_proj", "out_proj"]))
            encoder.train()
            te_trainable += [p for p in encoder.parameters()
                             if p.requires_grad]
        trainable = trainable + te_trainable
        # テキストエンコーダは学習率を下げないと崩れる。
        param_groups.append(
            {"params": te_trainable, "lr": getattr(args, "te_lr", 5e-5)})
    optimizer = torch.optim.AdamW(param_groups)
    total_steps = args.max_steps or len(items) * args.epochs
    rng = random.Random(2026)
    order = list(range(len(items)))
    losses = []
    started = time.time()
    step_times = []
    for step in range(total_steps):
        if step % len(order) == 0:
            rng.shuffle(order)
        index = order[step % len(order)]
        step_started = time.time()
        latent = latents[index].to(device, dtype)
        noise = torch.randn_like(latent)
        timesteps = torch.randint(
            0, scheduler.config.num_train_timesteps, (1,), device=device)
        noisy = scheduler.add_noise(latent, noise, timesteps)
        # SDXLの追加条件: 元サイズ・切り抜き位置・目標サイズ。
        add_time_ids = torch.tensor(
            [[resolution, resolution, 0, 0, resolution, resolution]],
            device=device, dtype=dtype)
        if train_te:
            embed, pool = _encode_caption_live(
                (tokenizers, encoders), captions[index], device, torch)
        else:
            embed = embeds[index].to(device, dtype)
            pool = pooled[index].to(device, dtype)
        prediction = unet(
            noisy, timesteps,
            encoder_hidden_states=embed,
            added_cond_kwargs={
                "text_embeds": pool,
                "time_ids": add_time_ids,
            }).sample
        loss = F.mse_loss(prediction.float(), noise.float())
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable, 1.0)
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        losses.append(float(loss.detach().cpu()))
        step_times.append(time.time() - step_started)
        # 発熱・停止で途中結果を失わないよう中間チェックポイントを残す。
        if args.save_every and (step + 1) % args.save_every == 0 \
                and step + 1 < total_steps:
            save_lora(unet, Path(args.out) / "checkpoint-{}".format(step + 1),
                      *(encoders if train_te else (None, None)))
        if step % 10 == 0 or step == total_steps - 1:
            print(json.dumps({
                "step": step + 1, "total_steps": total_steps,
                "loss": round(losses[-1], 4),
                "loss_avg10": round(sum(losses[-10:]) / len(losses[-10:]), 4),
                "sec_per_step": round(
                    sum(step_times[-10:]) / len(step_times[-10:]), 2),
                "elapsed_sec": round(time.time() - started),
                "max_rss_gb": round(
                    resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                    / 1e9, 2),
            }), flush=True)

    out_dir = Path(args.out)
    save_lora(unet, out_dir, *(encoders if train_te else (None, None)))
    result = {
        "steps": total_steps, "rank": args.rank, "lr": args.lr,
        "resolution": resolution, "image_count": len(items),
        "loss_first10": round(sum(losses[:10]) / min(10, len(losses)), 4),
        "loss_last10": round(sum(losses[-10:]) / len(losses[-10:]), 4),
        "sec_per_step": round(sum(step_times) / len(step_times), 2),
        "elapsed_sec": round(time.time() - started, 1),
        "max_rss_gb": round(
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9, 2),
        "character": getattr(args, "character", "") or "all",
        "train_text_encoder": train_te,
        "triggers": {item["character"]: item["trigger"] for item in items},
        "note": ("UNet＋テキストエンコーダLoRA。" if train_te
                 else "UNetのみLoRA（テキストエンコーダは凍結）。")
                + "既存作品は学習していない。商用化・配布・公開前提なし。",
    }
    (out_dir / "training.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1))
    print(json.dumps(result, ensure_ascii=False))
    return result


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    dataset = sub.add_parser("dataset")
    dataset.add_argument("--work-id", required=True)
    dataset.add_argument("--db", default="data/manga.db")
    dataset.add_argument("--out", required=True)
    dataset.add_argument("--per-character", type=int, default=24)
    dataset.add_argument("--steps", type=int, default=28)
    dataset.add_argument("--seed", type=int, default=20261231)
    dataset.add_argument("--ip-scale", type=float, default=0.6)
    train = sub.add_parser("train")
    train.add_argument("--dataset", required=True)
    train.add_argument("--out", required=True)
    train.add_argument("--epochs", type=int, default=10)
    train.add_argument("--max-steps", type=int, default=0)
    train.add_argument("--rank", type=int, default=16)
    train.add_argument("--lr", type=float, default=1e-4)
    train.add_argument("--resolution", type=int, default=768)
    train.add_argument("--save-every", type=int, default=100)
    train.add_argument("--character", default="",
                       help="このキャラだけのLoRAを学習する（名前かname_en）")
    train.add_argument("--train-text-encoder", action="store_true",
                       help="テキストエンコーダにもLoRAを学習する"
                            "（トリガー弁別強化、メモリ・時間増）")
    train.add_argument("--te-lr", type=float, default=5e-5,
                       help="テキストエンコーダ側の学習率")
    args = parser.parse_args()
    if args.command == "dataset":
        generate_dataset(args)
    else:
        train_lora(args)


if __name__ == "__main__":
    main()
