"use strict";
// Offline candidates only. This never changes the reviewed district list.
const { pointFor, milesBetween } = require("../site/list.js");
const { restaurants } = require("../site/data.json");

function distinctSites(includeEstimates) {
  const sites = new Map();
  for (const branch of restaurants) {
    const point = pointFor(branch);
    if (!point || (!includeEstimates && point.status !== "exact")) continue;
    const key = [point.lat, point.lon].join();
    if (!sites.has(key)) sites.set(key, { ...point, ids: [] });
    sites.get(key).ids.push(branch.id);
  }
  return [...sites.values()].sort((a, b) => a.lat - b.lat || a.lon - b.lon);
}

function candidates(sites, distances, radius, minimum) {
  // Include each site itself. Coordinate order breaks ties between equally near sites.
  const neighbors = distances.map((row) => row.flatMap((meters, j) => meters <= radius ? [j] : []));
  const core = neighbors.map((near) => near.length >= minimum);
  const assigned = new Map();
  const groups = [];
  for (const i of sites.keys()) {
    if (!core[i] || assigned.has(i)) continue;
    const group = new Set([i]);
    groups.push(group);
    // Set iteration also visits the newly connected core sites.
    for (const site of group) {
      assigned.set(site, group);
      for (const j of neighbors[site]) if (core[j]) group.add(j);
    }
  }
  // A non-core site joins its nearest core. It cannot connect two groups.
  for (const i of sites.keys()) {
    if (core[i]) continue;
    const closest = neighbors[i].filter((j) => core[j]).sort((a, b) => distances[i][a] - distances[i][b])[0];
    if (closest !== undefined) assigned.get(closest).add(i);
  }
  return groups.map((group) => [...group].flatMap((i) => sites[i].ids).sort());
}

for (const includeEstimates of [false, true]) {
  const sites = distinctSites(includeEstimates);
  const distances = sites.map(({ lat, lon }) =>
    sites.map((point) => milesBetween({ latitude: lat, longitude: lon }, point) * 1609.344));
  for (const radius of [100, 125, 150, 200, 250, 300, 350, 400, 500]) {
    for (const minimum of [3, 4, 5]) {
      const groups = candidates(sites, distances, radius, minimum);
      console.log(JSON.stringify({
        includeEstimates, sites: sites.length, radius, minimum,
        clusters: groups.length, branches: groups.flat().length, groups,
      }));
    }
  }
}
