// Compare the visible artwork, skipping the frame, numbers and ammo.
function vector(rgb, removeTint = false) {
  const mean = [0, 0, 0];
  for (let i = 0; i < rgb.length; i++) mean[i % 3] += rgb[i] / 64;
  const grey = (mean[0] + mean[1] + mean[2]) / 3;
  const v = new Float32Array(rgb.length);
  let sum = 1;
  for (let i = 0; i < v.length; i++) {
    v[i] = rgb[i] - (removeTint ? mean[i % 3] : 0.5 * (mean[i % 3] + grey));
    sum += v[i] * v[i];
  }
  const scale = 1 / Math.sqrt(sum);
  for (let i = 0; i < v.length; i++) v[i] *= scale;
  return v;
}

// Overlays and enchant glints can obscure part of the 8 × 8 reference.
// Recheck a clear lead with a matching stat badge, omitting the eight worst cells.
function visibleArtScore(sample, ref) {
  const cells = [];
  for (let i = 0; i < ref.length; i += 3) {
    let error = 0;
    for (let c = i; c < i + 3; c++) error += (sample[c] - ref[c]) ** 2;
    cells.push({ i, error });
  }
  cells.sort((a, b) => a.error - b.error);
  let dot = 0,
    base = 0,
    match = 0;
  for (const { i } of cells.slice(0, -8))
    for (let c = i; c < i + 3; c++) {
      dot += sample[c] * ref[c];
      base += ref[c] ** 2;
      match += sample[c] ** 2;
    }
  return base * match > 0 ? dot / Math.sqrt(base * match) : 0;
}

// A full health bar stays aligned with the ten slots even when the HUD is cropped.
function healthBar({ width, height, data }, player) {
  let first,
    last,
    widest = 0,
    cx;
  const step = Math.max(1, Math.floor(width / 800));
  for (let dy = 0; dy < height; dy += step) {
    const y = player ? height - 1 - dy : dy;
    if (first !== undefined && Math.abs(y - first) > widest * 0.06) break;
    let left,
      right,
      green = 0;
    for (let x = 0; x < width; x += step) {
      const i = (y * width + x) * 4;
      const g = data[i + 1];
      if (g < 100 || Math.max(data[i], data[i + 2]) >= 0.65 * g) continue;
      if (left === undefined || x - right > width * 0.04 || (green < width * 0.01 && x - right > step * 3)) {
        left = x;
        green = 0;
      }
      right = x;
      green += step;
      const span = right - left + step;
      if (span < 0.32 * width || green < 0.87 * span) continue;
      const u = span / 5.84;
      if (height - dy < u * 2) continue;
      first ??= y;
      last = y;
      if (span > widest) {
        widest = span;
        cx = (left + right) / 2;
      }
    }
  }
  if (!widest) return [];
  const u = widest / 5.84;
  return (player ? [-1.29, -1.36] : [1.27, 1.3]).map((offset) => [cx, (first + last) / 2 + offset * u, u]);
}

// The lower skill panel grows from 3 icons per side to 2 rows, then 3 staggered rows.
// The opponent uses 2 rows. The colored border is outside the reference.
function matchSkills(image, refs, bar, player, at) {
  if (!bar || !refs.length) return [];
  const [cx, y, u] = bar;
  const cy = y + (player ? 1.29 : -1.27) * u;
  const threshold = 0.82;
  const data = image.data;
  function rim(x, y, item, span) {
    const counts = { bronze: 0, silver: 0, gold: 0, diamond: 0, legendary: 0 };
    for (let j = 0; j < 72; j++) {
      for (const radius of [0.72, 0.77, 0.82, 0.87]) {
        const a = (j * Math.PI) / 36;
        const k = at(x + Math.cos(a) * span * radius, y + Math.sin(a) * span * radius);
        const r = data[k],
          g = data[k + 1],
          b = data[k + 2];
        if (b > 145 && b - r > 32 && g > r + 16) counts.diamond += 2;
        else if (r > 120 && g > 88 && g > b + 36 && g > r * 0.63) counts.gold++;
        else if (r > 88 && r > g * 1.52 && g > b + 7) counts.bronze++;
        else if (r > 90 && Math.abs(r - b) < 45 && Math.abs(g - r) < 32) counts.silver++;
      }
    }
    // Bronze borders have a narrower copper band and a bright gold highlight.
    counts.bronze *= 1.45;
    return Object.keys(item.levels).sort((a, b) => counts[b] - counts[a])[0];
  }
  function identify(cx, cy, span, found) {
    if (cx < span || cy < span || cx + span >= image.width || cy + span >= image.height) return;
    let score = threshold,
      best;
    for (const dx of [0, -0.014, 0.014])
      for (const dy of [0, -0.014, 0.014]) {
        const rgb = new Float32Array(192);
        for (let i = 0; i < 24; i++)
          for (let j = 0; j < 24; j++) {
            const k = at(
              cx + dx * u + ((i + 0.5) / 24 - 0.5) * span,
              cy + dy * u + ((j + 0.5) / 24 - 0.5) * span,
            );
            const pos = (Math.floor(j / 3) * 8 + Math.floor(i / 3)) * 3;
            for (let c = 0; c < 3; c++) rgb[pos + c] += data[k + c] / 9;
          }
        const v = vector(rgb);
        for (const { ref, item } of refs) {
          let dot = 0;
          for (let k = 0; k < v.length; k++) dot += ref[k] * v[k];
          if (dot > score) {
            score = dot;
            best = item;
          }
        }
      }
    if (best && score > (found.get(best.id)?.score ?? 0))
      found.set(best.id, { item: best, tier: rim(cx, cy, best, span), score });
  }
  // The compact and full grids sometimes share a single match. Score each layout as a whole.
  const layouts = [];
  function grid(width, rows, offset) {
    const found = new Map();
    for (const sign of [-1, 1])
      for (let row = 0; row < rows; row++)
        for (let col = 0; col < 3; col++) {
          const [dx, dy] = offset(row, col);
          identify(cx + sign * dx * u, cy + dy * u, width * u, found);
        }
    const skills = [...found.values()];
    layouts.push({ skills, score: skills.reduce((sum, s) => sum + s.score - threshold, 0) });
  }
  grid(0.31, 2, (row, col) => [2.75 - col * 0.745, player ? 0.56 + 0.745 * row : -0.59 - 0.725 * row]);
  if (player) {
    grid(0.267, 3, (row, col) => [2.85 - (col + 0.5 * (row % 2)) * 0.657, 0.46 + 0.464 * row]);
    grid(0.4, 1, (_, col) => [2.665 - 0.645 * col, col === 1 ? 1.235 : 0.655]);
  }
  return layouts.sort((a, b) => b.score - a.score)[0].skills;
}

// Some distinct skills share the same artwork. Prefer a matching hero only
// when several recognizable items support it, and let the user override it.
export function skillCandidates(item, skills, rows) {
  const same = skills.filter((other) => other.ref === item.ref);
  if (same.length < 2) return [item];
  const heroes = rows
    .filter((r) => r.sim >= 0.68)
    .map((r) => r.choices[0].item.hero)
    .filter((h) => h && h !== 'Common');
  const hero = heroes.find(
    (h) => heroes.length >= 2 && heroes.filter((v) => v === h).length > heroes.length / 2,
  );
  const weight = (s) => (hero && s.heroes?.includes(hero) ? 2 : Number(s.heroes?.includes('Common')));
  return same.sort((a, b) => weight(b) - weight(a));
}

export function scanner(items, skillList = []) {
  const groups = [[], [], [], []];
  const skillRefs = skillList.filter((item) => item.ref).map((item) => ({
    item,
    ref: vector(Uint8Array.from(atob(item.ref), (c) => c.charCodeAt(0))),
  }));
  for (const item of items) {
    if (item.ref)
      groups[item.size].push({
        item,
        ref: vector(
          Uint8Array.from(atob(item.ref), (c) => c.charCodeAt(0)),
          item.size === 3,
        ),
      });
  }
  // Tiny can fit medium art in a single slot. Keep native dimensions on the template.
  const smallCandidates = [...groups[1], ...groups[2]];
  return function scan(image, area = 'auto', slots = 10) {
    const { width: w, height: h, data } = image;
    const s = Math.min(w, (h * 16) / 9);
    const layouts = {
      end:
        w / h > 1.8
          ? [[w - 0.3692 * s, h / 2 - 0.0436 * s, 0.05738 * s]]
          : [[w - 0.367 * s, h / 2 - 0.0436 * s, 0.05685 * s]],
      player: [
        [w / 2, h / 2 + 0.067 * s, 0.059 * s],
        [w / 2, h / 2 + (0.067 * h * 16) / 9, (0.059 * h * 16) / 9],
      ],
      opponent: [
        [w / 2, h / 2 - 0.058 * s, 0.059 * s],
        [w / 2, h / 2 - (0.058 * h * 16) / 9, (0.059 * h * 16) / 9],
      ],
      crop: [
        [w / 2, h / 2, w / slots],
        [w / 2, h / 2, Math.min(w / slots, h / 2)],
      ],
    };
    const tries = area === 'auto' ? (w / h > 2.55 ? ['crop'] : ['end', 'player']) : [area];
    if (tries.includes('player')) layouts.player.push(...healthBar(image, true));
    if (tries.includes('opponent')) layouts.opponent.push(...healthBar(image, false));
    function at(x, y) {
      return (
        (Math.min(h - 1, Math.max(0, Math.round(y))) * w + Math.min(w - 1, Math.max(0, Math.round(x)))) * 4
      );
    }
    function sample(cx, cy, u, size) {
      const rgb = new Float32Array(192);
      const clean = new Float32Array(192);
      const counts = new Uint8Array(64);
      let dark = 0;
      for (let y = 0; y < 32; y++)
        for (let x = 0; x < 32; x++) {
          const j = at(
            cx + ((x + 0.5) / 32 - 0.5) * (size - 0.34) * u,
            cy + ((y + 0.5) / 32 - 0.5) * 1.44 * u,
          );
          const p = ((y >> 2) * 8 + (x >> 2)) * 3;
          for (let k = 0; k < 3; k++) rgb[p + k] += data[j + k] / 16;
          // Battle statistics dim the art. Ignore the bright numbers and their black outlines.
          const peak = Math.max(data[j], data[j + 1], data[j + 2]);
          if (peak > 102) continue;
          dark++;
          if (peak < 16) continue;
          counts[p / 3]++;
          for (let k = 0; k < 3; k++) clean[p + k] += data[j + k];
        }
      if (dark > 800) {
        for (let i = 0; i < clean.length; i++) {
          const n = counts[Math.floor(i / 3)];
          clean[i] = n ? clean[i] / n : 48;
        }
        return vector(clean, size === 3);
      }
      return vector(rgb, size === 3);
    }
    function guessTier(row) {
      const { cx, cy, u, size, choices } = row;
      const counts = { bronze: 0, silver: 0, gold: 0, diamond: 0 };
      for (let i = -16; i <= 16; i++)
        for (const sign of [-1, 1]) {
          for (const j of [0.032, 0.045, 0.059, 0.073]) {
            for (const k of [
              at(cx + sign * u * (size / 2 - j), cy + i * 0.044 * u),
              at(cx + i * 0.023 * u * size, cy + sign * (1 - j) * u),
            ]) {
              const r = data[k],
                g = data[k + 1],
                b = data[k + 2];
              if (b > 145 && b - r > 38 && g > r + 16) counts.diamond++;
              else if (r > 138 && g > 98 && g > b + 45 && g > r * 0.65) counts.gold++;
              else if (r > 95 && r > g * 1.5 && g > b + 11) counts.bronze++;
              else if (r > 110 && Math.abs(b - r) < 36 && Math.abs(g - r) < 27) counts.silver++;
            }
          }
        }
      counts.diamond *= 1.7;
      counts.gold *= 1.15;
      counts.bronze *= 1.3;
      const tier = Object.keys(choices[0].item.levels).sort((a, b) => (counts[b] || 0) - (counts[a] || 0))[0];
      return tier;
    }
    function fit([cx, cy, u], count) {
      const left = cx - (u * count) / 2;
      const best = [{ score: 0, rows: [] }];
      for (let end = 1; end <= count; end++) {
        best[end] = best[end - 1];
        for (let size = 1; size <= Math.min(end, 3); size++) {
          const start = end - size;
          const x = left + (start + size / 2) * u;
          const v = sample(x, cy, u, size);
          const choices = [];
          for (const { ref, item } of size === 1 ? smallCandidates : groups[size]) {
            let score = 0;
            for (let j = 0; j < v.length; j++) score += v[j] * ref[j];
            if (item.size !== size && (score < 0.53 || visibleArtScore(v, ref) < 0.72)) continue;
            if (choices.length < 5 || score > choices[4].score) {
              choices.push({ item, score });
              choices.sort((a, b) => b.score - a.score);
              if (choices.length > 5) choices.pop();
            }
          }
          if (!choices.length) continue;
          const sim = choices[0].score;
          const score = best[start].score + size * (sim - 0.48) - 0.045;
          if (score > best[end].score)
            best[end] = { score, rows: [...best[start].rows, { cx: x, cy, u, size, start, choices, sim }] };
        }
      }
      return { ...best[count], cx, cy, u, count };
    }
    let result = { score: -1, rows: [] };
    for (const key of tries) {
      for (const geo of layouts[key]) {
        const count = key === 'crop' ? slots : 10;
        const candidate = fit(geo, count);
        if (candidate.score > result.score) result = { ...candidate, area: key };
      }
    }
    for (const row of result.rows) {
      // When the combat totals cover a small item, compare the unoccluded bands.
      if (row.size === 1 && row.sim < 0.68 && ['player', 'opponent'].includes(result.area)) {
        const v = sample(row.cx, row.cy - row.u * 0.03, row.u, 1);
        const alternatives = groups[1]
          .map(({ item, ref }) => {
            let score = 0;
            for (const vertical of [true, false]) {
              let dot = 0,
                base = 0,
                match = 0;
              for (let i = 0; i < 192; i++) {
                if (vertical ? i % 24 >= 5 && i % 24 < 19 : i >= 48 && i < 144) continue;
                dot += v[i] * ref[i];
                base += ref[i] ** 2;
                match += v[i] ** 2;
              }
              if (base * match > 0) score = Math.max(score, dot / Math.sqrt(base * match));
            }
            return { item, score: 0.95 * score };
          })
          .sort((a, b) => b.score - a.score);
        if (alternatives[0]?.score > row.sim + 0.08 && alternatives[0].score > 0.65) {
          const best = alternatives[0];
          row.choices = [best, ...row.choices.filter((c) => c.item !== best.item)].slice(0, 5);
          row.sim = best.score;
        }
      }
      row.tier = guessTier(row);
      row.values = readBadges(image, row);
      const [first, next] = row.choices;
      if (
        row.sim >= (first.item.size > row.size ? 0.53 : 0.58) &&
        row.sim < 0.68 &&
        row.sim - (next?.score ?? 0) >= 0.1 &&
        Object.keys(row.values).some((key) => first.item.levels[row.tier][key] > 0)
      ) {
        const ref = groups[first.item.size].find(({ item }) => item === first.item).ref;
        const visible = visibleArtScore(sample(row.cx, row.cy, row.u, row.size), ref);
        first.score = Math.max(row.sim, visible);
        row.sim = first.score;
      }
      const multi = readMulticast(row, data, at);
      if (multi) row.values.multi = multi;
    }
    const bar = layouts[result.area]?.[2];
    result.skills = matchSkills(image, skillRefs, bar, result.area === 'player', at);
    for (const skill of result.skills) {
      const choices = skillCandidates(skill.item, skillList, result.rows).filter((s) => s.levels[skill.tier]);
      if (choices.length > 1) {
        skill.item = choices[0];
        skill.choices = choices;
      }
    }
    return result;
  };
}

// Compare the entire white ×2 or ×3 mark near the top, away from combat totals.
const multicastMasks = [
  [
    0xf8, 0x1fc, 0x3fc, 0x38e, 0x706, 0x183000e, 0xc2000e, 0xe6001c, 0x6c003c, 0x7c0078, 0x7800f0, 0x7c01e0,
    0x6e01e0, 0xc603c0, 0x1c307ff, 0x18387fe, 0x7e,
  ],
  [
    0x7f8, 0x7fc, 0x3fc, 0x3fc, 0x38, 0x1830078, 0x1c70070, 0xe600fc, 0xec00fc, 0x7c001c, 0x38000e, 0x7c000e,
    0xee000e, 0xc6001e, 0x1c703fc, 0x18307fc, 0x7f0,
  ],
];
function readMulticast({ cx, cy, u }, data, at) {
  if (u < 65) return;
  const scale = u / 151;
  const ink = [];
  for (let y = 0; y < 39; y++) {
    let line = 0;
    for (let x = 0; x < 49; x++) {
      const k = at(cx + (x - 24) * scale, cy + (y - 126) * scale);
      line = ((line << 1) | (Math.min(data[k], data[k + 1], data[k + 2]) > 155 ? 1 : 0)) & 0x1ffffff;
      if (x >= 24) ink.push(line);
    }
  }
  let best = Infinity,
    multi;
  for (const [i, mask] of multicastMasks.entries())
    for (let start = 0; start < 23 * 25; start++) {
      let diff = 0;
      for (let j = 0; j < mask.length; j++) {
        let bits = ink[start + j * 25] ^ mask[j];
        while (bits) {
          bits &= bits - 1;
          diff++;
        }
      }
      if (diff < best) {
        best = diff;
        multi = i + 2;
      }
    }
  if (best < 63) return multi;
}

// Normalized 7 × 11 masks for the small numerals above the cards.
const glyphs = [
  '18999607987895893049798102889810289981028898102889810288896179749878931988831',
  '38999868999999279999916999991699999279999916999991699998169999816999991599996',
  '19999406998993882059700006980000894000998000698200599100699000099988887999993',
  '99999905999990022997000299000079950007999400000970000099000279599999927977500',
  '00096000049800008930004990000993160399099089419909999999899999301039900003960',
  '79999905999994599454359400005999910199999400001990000099000039849999929999910',
  '09999402999991998112099222009999841999999399222999900099992029829999921999922',
  '98999938999999033399600008920004980022990002499000099300029900008920002860000',
  '09898405999992990039999205995999991599999198003999900099991049759999902999910',
  '09999808999994992029899002999963699399999903999990023499000089636999934898430',
].map((s) => Array.from(s, (c) => Number(c) / 9));

function readBadges({ width, height, data }, { cx, cy, u, size, choices, tier }) {
  const values = {};
  const base = choices[0].item.levels[tier];
  const top = Math.round(cy - 1.055 * u);
  const bottom = Math.round(cy - 0.865 * u);
  if (top < 0 || bottom >= height || u < 44) return values;
  const left = Math.max(0, Math.round(cx - Math.min(0.84, size * 0.5) * u));
  const right = Math.min(width, Math.round(cx + Math.min(0.84, size * 0.5) * u));
  const mask = [];
  const spans = [];
  let prev = false;
  for (let x = left; x < right; x++) {
    let n = 0;
    const col = [];
    for (let y = top; y < bottom; y++) {
      const k = 4 * (y * width + x);
      const lo = Math.min(data[k], data[k + 1], data[k + 2]);
      const ink = lo > 158 && Math.max(data[k], data[k + 1], data[k + 2]) - lo < 60;
      col.push(ink);
      if (ink) n++;
    }
    mask.push(col);
    const active = n >= Math.max(1.4, u * 0.021);
    if (active) {
      if (prev) spans.at(-1).b++;
      else spans.push({ a: x - left, b: x - left + 1 });
    }
    prev = active;
  }
  const groups = [];
  for (const part of spans) {
    const width = part.b - part.a;
    if (width < 0.018 * u || width > 0.117 * u) continue;
    if (!groups.length || part.a - groups.at(-1).at(-1).b > 0.043 * u) groups.push([]);
    groups.at(-1).push(part);
  }
  for (const parts of groups) {
    if (parts.length > 5) continue;
    const x = left + Math.round((parts[0].a + parts.at(-1).b) / 2);
    const distance = Math.abs(cx - x) / u;
    if (![0, 0.21, 0.42, 0.63].some((p) => Math.abs(distance - p) < 0.077)) continue;
    let number = '';
    for (const { a, b } of parts) {
      let min = bottom - top,
        max = -1;
      for (let j = a; j < b; j++)
        for (let k = 0; k < bottom - top; k++)
          if (mask[j][k]) {
            min = Math.min(min, k);
            max = Math.max(max, k);
          }
      // A glint on the frame can sit above a digit, separated by a blank line.
      for (let y = max - 1; y > min; y--)
        if (!mask.slice(a, b).some((c) => c[y])) {
          min = y + 1;
          break;
        }
      const h = max - min + 1,
        w = b - a;
      if (h < 0.071 * u || h > 0.173 * u || w / u < 0.018 || w / u > 0.117 || w / h > 0.9) {
        number = '';
        break;
      }
      let score = 1,
        digit = '';
      for (let d = 0; d < 10; d++) {
        if (w / h < 0.45 !== (d === 1)) continue;
        let loss = 0;
        for (let i = 0; i < 77; i++) {
          const px = a + Math.floor((((i % 7) + 0.5) / 7) * w);
          const py = min + Math.floor(((Math.floor(i / 7) + 0.5) / 11) * h);
          loss += (Number(mask[px][py]) - glyphs[d][i]) ** 2;
        }
        if (loss / 77 < score) {
          score = loss / 77;
          digit = String(d);
        }
      }
      if (score > (digit === '1' ? 0.21 : 0.175)) {
        number = '';
        break;
      }
      number += digit;
    }
    if (!number || (number.length > 1 && number[0] === '0')) continue;
    const votes = { damage: 0, burn: 0, poison: 0, shield: 0, green: 0 };
    let count = 0;
    for (let y = top; y < bottom; y++)
      for (let j = x - Math.floor(u * 0.153); j <= x + u * 0.153; j++) {
        if (j < 0 || j >= width) continue;
        const k = 4 * (y * width + j);
        const r = data[k],
          g = data[k + 1],
          b = data[k + 2];
        count++;
        if (r > 115 && r > 2 * g && r > 1.6 * b && b >= g * 0.78) votes.damage++;
        else if (r > 140 && r > 1.55 * g && g > b * 1.55 && g > 55) votes.burn++;
        else if (g > 50 && g > r * 1.65 && g >= b * 1.12 && b > r * 1.18) votes.poison++;
        else if (r > 140 && g > 100 && g > 1.6 * b && r > g * 1.06) votes.shield++;
        else if (g > 50 && g > r * 1.22 && g >= b * 1.3 && r > b * 0.9) votes.green++;
      }
    const best = Object.keys(votes).sort((a, b) => votes[b] - votes[a])[0];
    if (votes[best] / count <= (number.length >= 3 ? 0.24 : 0.27)) continue;
    if (best !== 'green') values[best] = Number(number);
    else if (Boolean(base.heal) !== Boolean(base.regen))
      values[base.regen ? 'regen' : 'heal'] = Number(number);
    else if (
      !base.regen &&
      base.effects.some(([, text]) => /\bheal (?:equal to|for) \d+% of your max health/i.test(text))
    )
      values.heal = Number(number);
  }
  return values;
}
