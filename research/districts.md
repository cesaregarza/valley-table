# Food districts

The December 19, 2026 review covers **82 of 546 branches** in the December 18
guide (15.0%). They represent 80 restaurants across six cities. Taco Palenque
and Costa Messa each appear in two districts. All areas still includes the
other 464 branches when Around here is off.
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
| `mercado-district` | Mercado District, McAllen | 4400 N 23rd St | 5 |
| `downtown-mcallen` | Downtown McAllen | 116 S 17th St | 7 |
| `arts-district` | Main St Arts District, McAllen | 905 N Main St | 4 |
| `10th-central` | N 10th, 400–800, McAllen | 609 N 10th St | 7 |
| `west-expressway` | W Expy, 4000–4100, McAllen | 4013 W Expressway 83 | 4 |
| `downtown-brownsville` | Downtown Brownsville | E 12th St at E Adams St | 6 |
| `downtown-harlingen` | Downtown Harlingen | 204 E Jackson Ave | 4 |
| `west-griffin` | West Griffin Parkway, Mission | 401 W Griffin Pkwy | 5 |
| `south-jackson` | South Jackson Road, Pharr | 6811 S Jackson Rd | 5 |
| `downtown-port-isabel` | Downtown Port Isabel | 110 N Garcia St | 4 |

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
- The [Mercado District](https://www.themercadodistrict.com/) has five tenants
  at 4400 N 23rd. The address counts once in the scan. Two other nearby
  properties at 4401 and 4120 stay outside the district.
- [Downtown McAllen](https://visitmcallen.com/visit/must-try-restaurants-in-downtown-mcallen-tx/)
  centers on Guerra. The seven reviewed addresses exclude the truck parks and
  Bicentennial. The [arts district](https://theimasonline.org/culturaldistrict/)
  follows North Main from 701 to 1017. Keep the seven listings at 401–819
  North 10th in their own group, including [Mama’s Pizzeria](https://www.restaurantji.com/tx/mcallen/mamas-pizzeria-/).
- All four positions on the 4000 and 4100 blocks of West Expressway are
  estimates. The restaurants’ own listings, including [Costa Messa](https://costamessargv.com/contact/)
  at 4013 and [Zen Asian Bistro](https://zenasianbistrotx.com/) at 4129, support
  a separate strip west of Palms Crossing.
- [Delia’s](https://deliastamales.com/contact/) at 602 W Griffin in Mission and
  [J & B’s](https://jandbscafe.com/) at 204 E Jackson in Harlingen have enough
  address evidence to join their districts. Both remain out of distance
  results. East Griffin and the 1500 block lie outside the Mission group.
- Downtown Port Isabel includes four reviewed listings around the
  [lighthouse](https://portisabel-texas.com/blog/lighthouse/), on Garcia,
  Maxan and Queen Isabella Boulevard.

## Finding candidates

The December 18 offline export included 257 exact matches from Texas Geographic
Information Office StratMap address points (CC0) and 129 approximate matches.
The latter included 101 U.S. Census Bureau street-range estimates and 28 Texas
points whose municipality was inferred using Census boundaries. There were
232 distinct points from exact matches alone and 353 together.
Missing and disputed locations did not enter clustering. Of the 82 district
branches, 57 have exact matches, 17 have approximate matches and eight rely on
address evidence alone.

Run `node research/scan_districts.js` for one JSON line per trial, including
the branch IDs in each proposed group. This offline check uses the public
points in `site/list.js` and never writes to the membership list.

Count coincident points once, retaining the branch IDs at each. For each
radius and minimum, count points within the great-circle distance, including
the point itself. Connect neighboring points that meet the minimum, then
assign each remaining neighbor to its closest qualifying point, breaking
ties by coordinate order. Leave isolated points out. Restore the tenants
only after grouping. Each cell gives **candidate groups / branches** before
manual review.

| Radius | Exact, min 3 | Exact, min 4 | Exact, min 5 | With estimates, min 3 | Min 4 | Min 5 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 m | 3 / 13 | 1 / 4 | 0 / 0 | 8 / 32 | 1 / 4 | 0 / 0 |
| 125 m | 5 / 22 | 2 / 10 | 1 / 5 | 12 / 50 | 4 / 18 | 1 / 5 |
| 150 m | 8 / 33 | 2 / 10 | 2 / 10 | 17 / 71 | 7 / 32 | 2 / 10 |
| 200 m | 9 / 43 | 4 / 21 | 3 / 15 | 22 / 104 | 9 / 57 | 6 / 33 |
| 250 m | 12 / 59 | 5 / 28 | 4 / 23 | 25 / 128 | 15 / 87 | 7 / 48 |
| 300 m | 18 / 89 | 8 / 51 | 5 / 31 | 31 / 162 | 15 / 105 | 9 / 77 |
| 350 m | 20 / 102 | 11 / 71 | 5 / 35 | 30 / 179 | 20 / 142 | 9 / 86 |
| 400 m | 20 / 120 | 14 / 93 | 5 / 40 | 29 / 190 | 21 / 164 | 10 / 109 |
| 500 m | 19 / 132 | 12 / 108 | 8 / 80 | 30 / 214 | 20 / 180 | 12 / 139 |

At 300 m and a minimum of three, including approximate matches, Dove has
eight branches spanning 468 m. At 400 m it connects 26 over 2,878 m and at
500 m it connects 32 over 3,932 m. Auburn at 300 m pulls in two extra
branches near Trenton. Shorter distances can split useful areas too.
At 200 m the Brownsville group misses one of its six branches. The Pharr
group keeps all five at 300 m under every minimum. At 300 m and a minimum
of three, the Downtown McAllen candidate with estimates stretches 1,367 m
and includes 22 branches. Only seven fit the reviewed core. The seven-branch
Mercedes candidate still needs naming and boundary review.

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
