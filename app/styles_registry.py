from app import renderer

STYLES_CONFIG = {
    "whiteboard": {
        "name": "Whiteboard Sketch Reveal",
        "description": "Traces black outlines stroke-by-stroke then fades into color.",
        "min_images": 3,
        "render_fn": renderer.render_whiteboard,
    },
    "coloring": {
        "name": "Magic Paint-Splash Coloring",
        "description": "Splashes bright colors into a coloring page one region at a time.",
        "min_images": 3,
        "render_fn": renderer.render_coloring,
    },
    "phonics": {
        "name": "ABC & Phonics Flashcards",
        "description": "Giant bouncing letter intro with animated spelling tiles.",
        "min_images": 3,
        "render_fn": renderer.render_phonics,
    },
    "shadow_quiz": {
        "name": "Whose Shadow Is This?",
        "description": "Dark silhouette with 3-2-1 countdown and golden spotlight reveal.",
        "min_images": 3,
        "render_fn": renderer.render_shadow_quiz,
    },
    "counting": {
        "name": "Count With Me (1-2-3)",
        "description": "Objects pop in one-by-one with a pulsing number badge.",
        "min_images": 3,
        "render_fn": renderer.render_counting,
    },
    "odd_one_out": {
        "name": "Odd One Out (2x2 Puzzle)",
        "description": "Pick pairs (2, 4, or 6 images) for 2x2 visual mismatch puzzles.",
        "min_images": 2,
        "render_fn": renderer.render_odd_one_out,
    },
    "jigsaw": {
        "name": "Magic 3x3 Jigsaw Puzzle",
        "description": "9 puzzle pieces fly in from off-screen and snap into place.",
        "min_images": 3,
        "render_fn": renderer.render_jigsaw,
    },
}

STYLES_CONFIG.update({
    "macro_zoom": {
        "name": "Macro Zoom-Out Mystery",
        "description": "Starts zoomed 400% into a colorful patch and zooms out before the reveal.",
        "min_images": 3,
        "render_fn": renderer.render_macro_zoom,
    },
    "memory_game": {
        "name": "What Disappeared? (Memory Game)",
        "description": "Shows 4 cartoons, drops a curtain, and kids guess which 1 disappeared.",
        "min_images": 4,
        "render_fn": renderer.render_memory_game,
    },
    "mix_up_slot": {
        "name": "Mix-Up Slot Machine",
        "description": "Splits cartoons horizontally and spins the bottom half until it snaps right.",
        "min_images": 3,
        "render_fn": renderer.render_mix_up_slot,
    },
    "scratch_off": {
        "name": "Magic Scratch-Off Card",
        "description": "Scratches away shimmering gold foil in zigzag strokes with a magic wand.",
        "min_images": 3,
        "render_fn": renderer.render_scratch_off,
    },
    "color_hunt": {
        "name": "Find the Color! (Color Hunt)",
        "description": "4 cartoons appear and kids spot the Red, Yellow, Green, or Blue one.",
        "min_images": 4,
        "render_fn": renderer.render_color_hunt,
    },
})
