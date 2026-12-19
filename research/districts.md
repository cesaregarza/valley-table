# Food districts

The December 19, 2026 review covers **42 of 546 branches** in the December 18
guide (7.7%). They represent 41 restaurants across three cities. Taco Palenque
appears in two districts. All areas still includes the other 504 branches.
These are selected places to browse. The guide may miss tenants, especially
in shared buildings, at the edges of a center and where an address is unclear.

## Reviewed areas

[The membership list](districts.json) gives each district a permanent ID,
city, road reference, boundary notes, source links and explicit branch IDs.
The road reference helps identify the area. It does not locate a particular
door or imply a walking or driving distance.

| Link parameter | District | Road reference | Branches |
| --- | --- | --- | ---: |
| `palms-crossing` | Palms Crossing, McAllen | 3300 W Expressway 83 at Ware Rd | 6 |
| `la-plaza` | La Plaza Mall, McAllen | 2200 S 10th St | 8 |
| `10th-dove` | North 10th & Dove, McAllen | 5401 N 10th St at Dove Ave | 8 |
| `10th-auburn` | North 10th & Auburn, McAllen | N 10th St at Auburn Ave | 9 |
| `downtown-brownsville` | Downtown Brownsville | E 12th St at E Adams St | 6 |
| `south-jackson` | South Jackson Road, Pharr | 6811 S Jackson Rd | 5 |

- The [Palms Crossing directory](https://www.palmscrossing.com/directory)
  identifies six restaurants in the guide at 3000–3500 W Expressway 83. None
  has a usable point in the address export. Panera at 2800, NAPO at 3701 and
  Costa Messa at 4013 stay outside. A street match alone would overreach.
- Seven La Plaza tenants share one civic point at 2200 S 10th. Each has a
  separate branch ID. The [mall directory](https://www.simon.com/mall/la-plaza/stores/print)
  and [Logan’s location page](https://logansroadhouse.com/locations/us/tx/mcallen/2224-s-10th-street/)
  also identify the south restaurant on the ring road at 2224. The disputed
  7612 N 10th branch stays outside.
- Use cross streets to separate North 10th. Dove covers the reviewed
  5000–5499 addresses. Auburn spans several properties at 7700–8099 and
  1200 Auburn Ave. The 7500 and 7600 blocks near Trenton stay outside.
  A single shopping center name would mislabel the wider Auburn group.
- Downtown Brownsville covers a compact part of the
  [city center](https://www.brownsvilletx.gov/532/Downtown-Brownsville).
  South Jackson Road covers 6600–6999 in Pharr. Use the guide's reviewed
  Taquería Lalo name at 6907 even if an older link names another business.

## Finding candidates

The December 18 offline export included 257 exact matches from Texas Geographic
Information Office StratMap address points (CC0) and 129 approximate matches.
The latter included 101 U.S. Census Bureau street-range estimates and 28 Texas
points whose municipality was inferred using Census boundaries. There were
232 distinct points from exact matches alone and 353 together.
Missing and disputed locations did not enter clustering. Of the published 42,
27 have exact matches, nine have approximate matches and six rely on the
Palms Crossing directory.

Count coincident points once, retaining the branch IDs at each. For each
radius and minimum, count points within the great-circle distance, including
the point itself. Connect neighboring points that meet the minimum, then
assign each remaining neighbor to its closest qualifying point, breaking
ties by coordinate order. Leave isolated points out. Restore the tenants
only after grouping. Each cell gives **candidate groups / branches** before
manual review.

| Radius | Exact, min 3 | Exact, min 4 | With approximate, min 3 | With approximate, min 4 |
| ---: | ---: | ---: | ---: | ---: |
| 125 m | 5 / 22 | 2 / 10 | 12 / 50 | 4 / 18 |
| 200 m | 9 / 43 | 4 / 21 | 22 / 104 | 9 / 57 |
| 300 m | 18 / 89 | 8 / 51 | 31 / 162 | 15 / 105 |
| 400 m | 20 / 120 | 14 / 93 | 29 / 190 | 21 / 164 |
| 500 m | 19 / 132 | 12 / 108 | 30 / 214 | 20 / 180 |

At 300 m and a minimum of three, including approximate matches, Dove has
eight branches spanning 468 m. At 400 m it connects 26 over 2,878 m and at
500 m it connects 32 over 3,932 m. Auburn at 300 m pulls in two extra
branches near Trenton. Shorter distances can split useful areas too.
At 200 m the Brownsville group misses one of its six branches. The Pharr
group keeps all five across the sweep. Potential groups in Mercedes,
Mission, Harlingen and Port Isabel still need naming and boundary review.

## Correcting a district

1. Check the guide branch ID, street including suite, city and a current
   directory or local source. Edit `research/districts.json` and record the
   source and reason in that district's review notes. Keep the ID when
   correcting a name so shared links such as `/?district=10th-dove` keep working.
2. Run `python3 -IB research/build_districts.py` from the repository root.
   It copies just the labels, IDs and address checks into `site/list.js`.
   No coordinates, new requests or server files are needed.
3. Run `node --test tests/list.test.js` and check the affected links on the
   local guide. Update the expected counts for intentional membership changes.
   Submit the source and generated script together for review.

On a guide refresh an unrecognized ID or a changed street or city stays in
All areas until reviewed. New tenants never inherit a district from a shared
address. A change to price, hours, menu, display name or row order alone
leaves membership intact.
