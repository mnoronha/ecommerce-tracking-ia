"""Customer-facing catalog eligibility, using stored statuses by destination."""

from collections import defaultdict
from urllib.parse import urlsplit

from postgrest.exceptions import APIError

from ...database import paginate_query

_RETAIL = {
    "shopping": "shopping", "shopping_ads": "shopping",
    "surfacesacrossgoogle": "free_listings", "free_listings": "free_listings",
}
_ADS = {"displayads", "display_ads", "demand_gen_ads", "demand_gen_ads_discover_surface", "video_ads"}
_REJECTED = {"disapproved", "demoted"}


def placeholder_variant_counts(sb, client_id: str, snapshot: str) -> tuple[int, int]:
    rows = paginate_query(
        lambda: sb.table("merchant_products").select("id,offer_id,link,gtin")
        .eq("client_id", client_id).eq("snapshot_date", snapshot).ilike("channel", "online")
        .ilike("title", "teste%"),
    )
    variants = set()
    variants_with_gtin = set()
    for row in rows:
        handle = urlsplit(row.get("link") or "").path.rstrip("/").split("/")[-1].lower()
        if handle == "teste" and row.get("offer_id"):
            variants.add(row["offer_id"])
            if (row.get("gtin") or "").strip():
                variants_with_gtin.add(row["offer_id"])
    return len(variants), len(variants - variants_with_gtin)


def build_report_catalog(sb, client_id: str, snapshot: str | None) -> dict | None:
    if not snapshot:
        return None
    retail_filter = ",".join(sorted(_RETAIL))
    ads_filter = ",".join(sorted(_ADS))
    try:
        rows = paginate_query(
            lambda: sb.table("merchant_product_statuses").select("id,product_id,destination,approval_status")
            .eq("client_id", client_id).eq("snapshot_date", snapshot).like("product_id", "online:%")
            .or_(f"destination.in.({retail_filter}),and(destination.in.({ads_filter}),approval_status.eq.disapproved)"),
        )
    except APIError as exc:
        if exc.code != "57014":
            raise
        return None
    statuses = defaultdict(lambda: defaultdict(set))
    ads_blocked = defaultdict(set)
    for row in rows:
        dest, state, product = row["destination"], row["approval_status"], row["product_id"]
        if dest in _RETAIL:
            statuses[_RETAIL[dest]][state].add(product)
        elif dest in _ADS and state == "disapproved":
            ads_blocked[product].add(dest)
    if not statuses:
        return None
    groups = {dest: sorted(state["approved"]) for dest, state in statuses.items()}
    rejected = set().union(*(state[status] for state in statuses.values() for status in _REJECTED))
    covered = set.intersection(*(set(products) for products in groups.values())) if len(groups) == 2 else set()
    blocked_only_ads = set(ads_blocked).intersection(covered).difference(rejected)
    return {
        "snapshot": snapshot,
        "approved": {dest: len(products) for dest, products in groups.items()},
        "same_approved": len(groups) == 2 and groups["shopping"] == groups["free_listings"],
        "retail_rejected": len(rejected),
        "ads_only_restricted": len(blocked_only_ads),
        "includes_video": any("video_ads" in ads_blocked[pid] for pid in blocked_only_ads),
    }
