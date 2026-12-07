# Application icon

Created with the built-in image_gen tool for this program. The original generated PNG is `app-source.png`. `app.ico` contains 16, 24, 32, 48, 64, 128 and 256 px images; size-specific PNG files are used by Tkinter without a Pillow runtime dependency.

Final prompt:

> Create one production-ready Windows desktop application icon for a Korean shopping order collection and shipping management application. Use case: logo-brand. Asset type: app icon that must read beautifully at 16, 24, 32, 48 and 256 pixels. A single centered rounded-square royal-blue tile, with a very subtle deep navy-to-cobalt gradient, with a bold simple white parcel/carton pictogram in the center and one small vivid cyan curved synchronization arrow wrapping the lower right corner of the parcel. Strong original geometric silhouette, exceptionally clean, flat vector-like edges, thick consistent strokes, restrained professional business software appearance. The symbol should convey collecting marketplace orders and shipping them. No letters, no words, no numerals, no watermark, no mockup, no multiple options, no surrounding border, no extra decorative marks. Tile occupies about 88 percent of the square image, transparent outside the tile; icon centered and visually balanced. Avoid resemblance to any existing Playauto logo. Deliver the icon itself on genuine transparent background.

Generated PNGs are resized with Pillow Lanczos resampling and packaged into the Windows ICO format. The PyInstaller build embeds `app.ico` as its executable resource and includes `assets` for the window and header icons.
