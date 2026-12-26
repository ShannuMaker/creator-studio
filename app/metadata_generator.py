import random

STYLE_TEMPLATES = {
    "whiteboard": {
        "titles": [
            "Can You Guess What We Are Drawing? {items_short}! #Shorts",
            "Fun Whiteboard Drawing for Kids: {items_short}! #Shorts",
            "Guess the Drawing! {items_short} Art for Kids #Shorts",
        ],
        "intro": "Watch these cute drawings come to life stroke by stroke and guess each one before the color reveal!",
        "tags": ["whiteboard animation", "drawing for kids", "guess the drawing", "kids art"],
    },
    "coloring": {
        "titles": [
            "Magic Paint Splash Coloring: {items_short}! #Shorts",
            "Let's Color {items_short}! Fun Colors for Kids #Shorts",
            "Satisfying Kids Coloring Book: {items_short}! #Shorts",
        ],
        "intro": "Splash bright colors onto these cute pictures! A fun coloring book animation to help toddlers learn colors and names.",
        "tags": ["coloring for kids", "learn colors", "paint splash", "coloring book"],
    },
    "phonics": {
        "titles": [
            "ABC Phonics Fun! Learn {items_short} #Shorts",
            "Spell & Learn With Me: {items_short}! #Shorts",
            "Kids ABC Flashcards: {items_short} #Shorts",
        ],
        "intro": "Bounce along and spell each word letter by letter! Great for toddlers and preschoolers learning ABCs and phonics.",
        "tags": ["abc phonics", "learn to spell", "alphabet for kids", "toddler flashcards"],
    },
    "shadow_quiz": {
        "titles": [
            "Whose Shadow Is This? Guess {items_short}! #Shorts",
            "3-2-1 Shadow Quiz for Kids! Can You Guess? #Shorts",
            "Guess the Silhouette! {items_short} Quiz #Shorts",
        ],
        "intro": "Can you guess the mystery shadow before the 3-2-1 countdown ends? Shout out your answer before the spotlight reveal!",
        "tags": ["shadow quiz", "guess the animal", "kids guessing game", "silhouette quiz"],
    },
    "counting": {
        "titles": [
            "Count With Me 1-2-3! {items_short} #Shorts",
            "Fun Counting for Toddlers: {items_short}! #Shorts",
            "Learn Numbers With Cute {items_short}! #Shorts",
        ],
        "intro": "Point at the screen and count out loud together! A cheerful numbers video designed for toddlers and preschool learners.",
        "tags": ["counting for kids", "learn numbers", "123 for toddlers", "preschool math"],
    },
    "odd_one_out": {
        "titles": [
            "Find the Odd One Out! Kids Visual Puzzle #Shorts",
            "Spot the Different Picture in 3 Seconds! #Shorts",
            "Odd One Out Challenge for Kids: {items_short}! #Shorts",
        ],
        "intro": "Look closely at all four boxes! Can you spot the odd one out before the timer hits zero?",
        "tags": ["odd one out", "spot the difference", "kids brain teaser", "visual puzzle"],
    },
    "jigsaw": {
        "titles": [
            "Solve the Magic Puzzle! {items_short} #Shorts",
            "3x3 Kids Jigsaw Puzzle: Guess the Picture! #Shorts",
            "Watch the Pieces Snap! {items_short} Puzzle #Shorts",
        ],
        "intro": "Watch the flying puzzle pieces snap into place! Can you guess the picture before the final piece lands?",
        "tags": ["jigsaw puzzle for kids", "kids puzzle game", "guess the picture", "brain games for kids"],
    },
}

COMMON_TAGS = [
    "kids shorts",
    "youtube kids",
    "toddler learning",
    "preschool",
    "kids animation",
    "educational videos for kids",
    "shorts",
]


def generate_youtube_metadata(style_slug, labels, variant_idx=None):
    """Return auto-generated title (caption), description, and tags list."""
    clean_labels = [lbl.strip() for lbl in (labels or []) if lbl and lbl.strip()]

    if (style_slug or "").startswith("devotional_"):
        items_full = ", ".join(clean_labels) if clean_labels else "Sacred Devotion"
        items_short = ", ".join(clean_labels[:3]) if clean_labels else "Daily Devotion"

        dev_templates = {
            "devotional_wisdom": {
                "titles": [
                    "Daily Spiritual Wisdom: {items_short} 🙏 #Shorts",
                    "{items_short} — Timeless Bhakti & Peace ✨ #Shorts",
                    "Sacred Wisdom & Blessings of {items_short} 🕉️ #Shorts",
                ],
                "intro": "Pause for a moment of calm, reflection, and timeless spiritual wisdom.",
                "tags": ["daily wisdom", "bhagavad gita", "spiritual quotes", "hindu philosophy"],
            },
            "devotional_darshan": {
                "titles": [
                    "Peaceful Darshan: {items_short} 🙏 #Shorts",
                    "Divine Blessings of {items_short} ✨ #Shorts",
                    "Sacred Darshan — {items_short} 🕉️ #Shorts",
                ],
                "intro": "Experience a peaceful moment of divine darshan and positive energy.",
                "tags": ["darshan", "divine blessings", "morning prayer", "temple vibes"],
            },
            "devotional_symbolism": {
                "titles": [
                    "Sacred Meaning of {items_short} 🕉️ #Shorts",
                    "Hidden Spiritual Symbolism: {items_short} ✨ #Shorts",
                    "Know the Sacred Significance of {items_short} 🙏 #Shorts",
                ],
                "intro": "Discover the deeper spiritual symbolism and timeless meaning behind our sacred traditions.",
                "tags": ["sacred symbolism", "sanatana dharma", "hindu culture", "spiritual meaning"],
            },
        }

        tpl = dev_templates.get(style_slug, dev_templates["devotional_wisdom"])
        titles = tpl["titles"]
        idx = variant_idx % len(titles) if variant_idx is not None else random.randrange(len(titles))
        title = titles[idx].format(items_short=items_short)[:100]

        hashtags = [
            "#Shorts",
            "#Devotional",
            "#Bhakti",
            "#Spirituality",
            "#SanatanaDharma",
        ] + [f"#{lbl.replace(' ', '')}" for lbl in clean_labels[:3]]

        description = (
            f"{tpl['intro']}\n\n"
            f"Featured: {items_full}\n\n"
            f"Subscribe for peaceful daily devotional Shorts and timeless wisdom. Om Shanti 🙏\n\n"
            f"{' '.join(hashtags)}"
        )

        dev_common_tags = [
            "devotional shorts",
            "bhakti",
            "spirituality",
            "indian devotional",
            "peaceful",
            "meditation",
            "sanatana dharma",
            "shorts",
        ]
        raw_tags = (
            [lbl.lower() for lbl in clean_labels]
            + [f"{lbl.lower()} status" for lbl in clean_labels[:2]]
            + tpl["tags"]
            + dev_common_tags
        )
        seen = set()
        tags = []
        for t in raw_tags:
            if t not in seen:
                seen.add(t)
                tags.append(t)

        return {
            "title": title,
            "description": description,
            "tags": tags[:15],
        }

    items_full = ", ".join(clean_labels) if clean_labels else "Fun Cartoons"
    items_short = ", ".join(clean_labels[:3]) if clean_labels else "Cute Cartoons"

    tpl = STYLE_TEMPLATES.get(
        style_slug,
        {
            "titles": ["Fun Kids Learning Short: {items_short}! #Shorts"],
            "intro": "Watch, guess, and learn with this cheerful animation for kids!",
            "tags": ["kids learning", "fun animation"],
        },
    )

    titles = tpl["titles"]
    idx = variant_idx % len(titles) if variant_idx is not None else random.randrange(len(titles))
    title = titles[idx].format(items_short=items_short)[:100]

    hashtags = [
        "#Shorts",
        "#KidsLearning",
        "#ToddlerVideos",
        f"#{style_slug.replace('_', '')}",
    ] + [f"#{lbl.replace(' ', '')}" for lbl in clean_labels[:3]]

    description = (
        f"{tpl['intro']}\n\n"
        f"Featured in this video: {items_full}\n\n"
        f"Like & Subscribe for new kids learning Shorts every day!\n\n"
        f"{' '.join(hashtags)}"
    )

    # Combine item labels + style tags + common tags (deduplicated, max 15 tags)
    raw_tags = (
        [lbl.lower() for lbl in clean_labels]
        + [f"{lbl.lower()} for kids" for lbl in clean_labels[:3]]
        + tpl["tags"]
        + COMMON_TAGS
    )
    seen = set()
    tags = []
    for t in raw_tags:
        if t not in seen:
            seen.add(t)
            tags.append(t)

    return {
        "title": title,
        "description": description,
        "tags": tags[:15],
    }

STYLE_TEMPLATES.update({
    "macro_zoom": {
        "titles": [
            "Zoom Out Mystery! Can You Guess {items_short}? #Shorts",
            "400% Close-Up Quiz for Kids: {items_short}! #Shorts",
        ],
        "intro": "Can you guess the picture from a super close-up before it zooms all the way out?",
        "tags": ["zoom out quiz", "close up mystery", "kids guessing game", "visual quiz"],
    },
    "memory_game": {
        "titles": [
            "What Disappeared? Kids Memory Game! #Shorts",
            "Test Your Memory! Which One Is Missing? #Shorts",
        ],
        "intro": "Remember all four pictures before the curtain drops! Can you spot which one disappeared?",
        "tags": ["memory game for kids", "what disappeared", "brain games for toddlers", "preschool quiz"],
    },
    "mix_up_slot": {
        "titles": [
            "Silly Mix-Up! Fix the {items_short} Slot Machine! #Shorts",
            "Funny Kids Animal Mix-Up! Spin to Fix It #Shorts",
        ],
        "intro": "Uh oh, these cartoons got mixed up! Watch the bottom half spin until it snaps into the right match!",
        "tags": ["funny kids shorts", "animal mix up", "toddler comedy", "match the picture"],
    },
    "scratch_off": {
        "titles": [
            "Magic Gold Scratch-Off! Reveal {items_short}! #Shorts",
            "Scratch & Reveal Surprise for Kids: {items_short} #Shorts",
        ],
        "intro": "Wave the magic wand and scratch off the shiny gold foil to see who is hiding underneath!",
        "tags": ["scratch off reveal", "surprise for kids", "satisfying kids animation", "magic wand"],
    },
    "color_hunt": {
        "titles": [
            "Color Hunt for Toddlers! Can You Spot the Color? #Shorts",
            "Learn Colors Quiz! Find the Color With {items_short} #Shorts",
        ],
        "intro": "Point at the screen and find the right color before the 3-2-1 countdown ends!",
        "tags": ["learn colors", "color hunt", "colors for toddlers", "preschool learning"],
    },
})
