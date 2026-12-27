# AI easel: for people new to AI

[中文](easy.zh-CN.md)

1. Open **AI easel** and press *Prepare everything*. It looks at the graphics card and disk, installs ComfyUI and downloads a fitting model.
   Pressing it again continues after an interruption.
2. Choose what and which look, describe it in one sentence, press *Draw*.
3. *Use it* cuts the picture out, makes real pixels and saves it to the library; a character can go straight to walking and attacking.

- **Change it / More like this**, **Picture to 3D** (check first, turn it in the page, `.glb`, sprites from every side).
- **Live dashboard**: the picture while it is drawn, step, speed, time left, load and temperature of the card. A small bar shows on every page.
- **Errors** come in plain words with buttons that fix them.
- **Learn the professional words**: click a picture → *How was this made?*

## Notes

- Stable Diffusion follows English only. A built-in list of about 750 game-art words translates Chinese; unknown words are shown. With a
  text AI or Codex connected, it translates the sentence instead.
- Settings are chosen per model family (`easy.tune`): SD 1.5, SDXL, Flux, Turbo / Lightning.
- Pictures live in `projects/<project>/easy/`, the newest 400 per project; saved assets are separate.
- The mirror offered after a failed download (hf-mirror.com) is a third-party site; a Hugging Face token is sent to huggingface.co only.
