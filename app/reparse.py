from .db import backfill_channel_keys, fetch_posts_for_reparse, replace_listings_for_post
from .listing_parser import parse_post_listings
from .channels import get_default_channel


def main():
    default = get_default_channel()
    if default:
        updated = backfill_channel_keys(default.key)
        if updated:
            print(f"Tagged {updated} existing posts with channel key {default.key!r}.")

    posts = fetch_posts_for_reparse()
    total_posts = 0
    total_listings = 0

    for post in posts:
        listings = parse_post_listings(
            post["text"],
            posted_at=post["posted_at"],
            message_id=post["message_id"],
        )
        count = replace_listings_for_post(post["id"], listings)
        total_posts += 1
        total_listings += count

    print(f"Reparsed {total_posts} posts into {total_listings} listings.")


if __name__ == "__main__":
    main()
