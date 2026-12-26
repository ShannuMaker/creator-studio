import sys
from app import db
from app.styles_registry import STYLES_CONFIG


def main():
    db.init_db()
    db.sync_styles(STYLES_CONFIG)
    styles = db.list_styles()

    print("\n=== KIDS YOUTUBE SHORTS STUDIO (9:16) ===")
    for idx, s in enumerate(styles, 1):
        print(f"  {idx}. {s['name']}  [{s['slug']}]  (Used images: {s['used_count']})")
    print("  0. Exit")

    choice = input("\nSelect style number: ").strip()
    if choice == "0":
        sys.exit(0)

    try:
        style = styles[int(choice) - 1]
    except (ValueError, IndexError):
        print("Invalid selection.")
        return

    slug = style["slug"]
    page = 1
    while True:
        rows, total = db.get_paginated_images(slug, filter_mode="unused", page=page, per_page=10)
        if not rows:
            print(f"\nNo unused images left for '{slug}'! Run scripts/seed_100_images.py.")
            return

        print(f"\n--- Unused Images for '{style['name']}' (Page {page}, Total unused: {total}) ---")
        for r in rows:
            print(f"  ID {r['id']:>3}: {r['label']}")

        raw = input("\nEnter image IDs separated by commas (e.g. 1,2,3), 'n' for next page, or 'q' to quit: ").strip()
        if raw.lower() == "n":
            page += 1
            continue
        if raw.lower() == "q":
            return

        try:
            ids = [int(x.strip()) for x in raw.split(",") if x.strip()]
        except ValueError:
            print("Please enter valid numeric IDs.")
            continue

        used = db.check_already_used(slug, ids)
        if used:
            names = ", ".join(f"{u['label']} (ID {u['id']})" for u in used)
            print(f"BLOCKED — Already used in '{slug}': {names}")
            continue

        items = db.get_images_by_ids(ids)
        if not items:
            print("No matching images found.")
            continue

        print(f"\nRendering '{style['name']}' with {[i['label'] for i in items]}...")
        out_path = STYLES_CONFIG[slug]["render_fn"](items)
        db.mark_images_used(slug, ids, out_path)
        print(f"\nSuccess! Video saved to: {out_path}")
        print("Images marked as USED for this style in PostgreSQL.")
        break


if __name__ == "__main__":
    main()
