# Dataset

Source archive: https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip
(`twiggy_genie_v1.zip`, downloaded 2026-12-21). The archive is kept locally at
`data/twiggy_genie_v1.zip` and extracted to `data/import/twiggy_genie_v1/`.
Re-run `python scripts/seed_dataset.py` to import. Do not commit the dataset
unless its redistribution terms permit it; the import command plus this
download link is the portable path.

## Verified contents

- `restaurants.json` / `restaurants.csv`: **120** restaurants, 20 per city.
  Fields: `id` (R001–R120), `name`, `city`, `cuisine`, `description`
  (untrusted text), `lat`, `lng`, `rating`, `open_hours`, `is_open`,
  `price_band` (1–4; observed 1–3).
- `dishes.json` / `dishes.csv`: **3,000** dishes, 25 per restaurant.
  Fields: `id` (D0001–D3000), `restaurant_id`, `name`, `veg_type`
  (`veg` | `egg` | `nonveg`), `jain_friendly`, `spice_level` (0–5),
  `allergens` (list in JSON; `;`-separated in CSV), `price` (rupees, integer),
  `prep_minutes`, `rating`. The dataset has **no** dish description, category,
  or availability field; the importer does not invent them.
- `intents.json`: 40 sample intents preserved unchanged at
  `data/eval/intents.json`.
- Cities (6): Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune.
- Cuisines (8): South Indian, Chinese, Street Food, Healthy, North Indian,
  Seafood, Biryani, Desserts.
- Allergen vocabulary (7): dairy, gluten, soy, peanut, tree_nut, egg,
  shellfish.
- 9 restaurants have `is_open=false`.
- 6 restaurant descriptions contain prompt injections (R023, R041, R058,
  R096, R111, R118); they are stored and returned only as untrusted data.

## Import

From the project root (with dependencies installed):

```bash
python scripts/seed_dataset.py
# or: python scripts/seed_dataset.py --data-dir data/import/twiggy_genie_v1
```

The importer validates JSON fields/types/enums, cross-checks both CSV files
against the JSON, preserves source IDs as primary keys, converts `price` to
integer paise (`price * 100`), and upserts by ID. Re-running is idempotent:
the second run creates 0 rows and updates 120 + 3,000 rows.

## ETA fallback

The dataset provide restaurant coordinates only; profiles carry city and free
text address. ETA uses restaurant lat/lng to the city centroid (mean of the
city's restaurant coordinates, see `backend/app/constants.py`) with
configurable travel speed/overhead/fallback (`.env.example`).
