import argparse
import json
from pathlib import Path


def build_panel_prompt(panel: dict, work: dict) -> str:
    parts = [
        "A Japanese manga comic panel",
        "black and white clean line art",
        "single panel",
        "detailed background",
        panel.get("scene", ""),
        panel.get("action", ""),
        panel.get("expression", ""),
        "no text",
        "no speech bubbles",
        "no onomatopoeia",
    ]
    return ", ".join(value for value in parts if value)


def generate_images_cli():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-json", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()

    import torch
    from diffusers import ModularPipeline

    with open(args.work_json, "r", encoding="utf-8") as handle:
        work = json.load(handle)

    scenario = work["scenario_json"]
    panels = scenario["pages"][0]["panels"]
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    model_path = "/Users/an/workspace/Anima-Base-v1.0-Diffusers"
    lora_path = "/Users/an/workspace/ComfyUI/models/loras/V1.safetensors"
    pipeline = ModularPipeline.from_pretrained(model_path)
    pipeline.load_components(dtype=torch.bfloat16)
    pipeline.load_lora_weights(lora_path, adapter_name="yumi")
    pipeline.set_adapters(["yumi"], adapter_weights=[0.8])
    pipeline.to("mps")

    results = []
    for index, panel in enumerate(panels, start=1):
        prompt = build_panel_prompt(panel, work)
        seed = args.seed + index - 1
        generator = torch.Generator(device="mps").manual_seed(seed)
        output = pipeline(
            prompt=prompt,
            height=512,
            width=512,
            num_inference_steps=20,
            generator=generator,
        )
        image_path = output_dir / "panel-{}.png".format(index)
        output.images[0].save(image_path)
        results.append(
            {
                "panel_no": index,
                "prompt": prompt,
                "seed": seed,
                "image_path": str(image_path),
            }
        )

    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    generate_images_cli()
