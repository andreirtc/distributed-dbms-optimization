const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const money = amount => new Intl.NumberFormat("en-PH", {style:"currency",currency:"PHP",minimumFractionDigits:0,maximumFractionDigits:2}).format(amount);
const categories = ["Coffee", "Matcha Series", "Non-Coffee", "Frappés", "Bakehouse"];
const CATEGORY_BY_SLUG = {
  "coffee": 0,
  "matcha-series": 1,
  "non-coffee": 2,
  "frappes": 3,
  "bakehouse": 4,
};
const CANONICAL_OPTION_ORDER = ["temperature", "size", "milk", "shots", "ice", "sweetness", "toppings", "serving"];

// CONTRACT_HELPERS_START
function normalizeCategoryIndex(category) {
  if (typeof category === "number" && Number.isInteger(category) && category >= 0 && category < categories.length) {
    return category;
  }
  if (typeof category === "string") {
    const key = category.trim().toLowerCase();
    if (Object.prototype.hasOwnProperty.call(CATEGORY_BY_SLUG, key)) return CATEGORY_BY_SLUG[key];
  }
  return -1;
}

function normalizeProductOptions(rawOptions, fallbackGlobalOptions, fallbackGroups) {
  const source = rawOptions && typeof rawOptions === "object"
    ? rawOptions
    : Object.fromEntries((fallbackGroups ?? []).filter(k => fallbackGlobalOptions?.[k]).map(k => [k, fallbackGlobalOptions[k]]));
  const rawKeys = Object.keys(source);
  const orderedKeys = [
    ...CANONICAL_OPTION_ORDER.filter(k => rawKeys.includes(k)),
    ...rawKeys.filter(k => !CANONICAL_OPTION_ORDER.includes(k)).sort(),
  ];
  const normalized = {};
  for (const code of orderedKeys) {
    const group = source[code];
    if (!group || !Array.isArray(group.values)) continue;
    normalized[code] = {
      label: group.label ?? code,
      multi: Boolean(group.multi),
      values: group.values.map(([label, cents]) => [label, Number(cents) / 100]),
    };
  }
  return {groups: Object.keys(normalized), options: normalized};
}

function normalizeCatalog(menu) {
  const legacyOptions = menu.options && typeof menu.options === "object" ? menu.options : null;
  return (menu.products ?? []).map(raw => {
    const presentation = raw.presentation && typeof raw.presentation === "object" ? raw.presentation : {};
    const merged = {...presentation, ...raw};
    const {groups, options: itemOptions} = normalizeProductOptions(raw.options, legacyOptions, raw.groups);
    return {
      ...merged,
      id: raw.id ?? raw.product_slug,
      category: normalizeCategoryIndex(raw.category),
      categorySlug: typeof raw.category === "string" ? raw.category : Object.keys(CATEGORY_BY_SLUG)[raw.category] ?? "",
      price: Number(raw.price_cents) / 100,
      description: merged.description ?? "",
      ingredients: Array.isArray(merged.ingredients) ? merged.ingredients : [],
      groups,
      options: itemOptions,
    };
  });
}

function generateGuestToken() {
  const bytes = new Uint8Array(32);
  crypto.getRandomValues(bytes);
  let binary = "";
  for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function formatSelectedOptions(selectedOptions) {
  if (!selectedOptions) return "";
  if (Array.isArray(selectedOptions)) return selectedOptions.filter(Boolean).join(" · ");
  if (typeof selectedOptions !== "object") return "";
  const keys = Object.keys(selectedOptions);
  const ordered = [
    ...CANONICAL_OPTION_ORDER.filter(k => keys.includes(k)),
    ...keys.filter(k => !CANONICAL_OPTION_ORDER.includes(k)).sort(),
  ];
  return ordered.flatMap(key => {
    const val = selectedOptions[key];
    return Array.isArray(val) ? val : [val];
  }).filter(label => label && label !== "As served").join(" · ");
}

function buildCheckoutPayload(orderId, branch, slot, cartLines) {
  return {
    order_id: orderId,
    branch,
    slot,
    items: cartLines.map(line => ({
      product_id: line.productId,
      quantity: line.quantity,
      options: line.selections,
    })),
  };
}
// CONTRACT_HELPERS_END

let products = [];
let isCatalogPreview = false;
// Illustrative recipe volumes in millilitres. Ice and solid toppings are outside the liquid ratio.
const baseVolumes = [
  [45,135,30], [60,155,0], [60,150,22,35], [135,65,0],
  [45,165,0], [45,115,45,0], [45,30,15,115,0], [60,150,0], [65,130,35], [45,155,40,0], [45,145,35,0], [45,150,35,0]
];
const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
const studio = $("#studio");
const accountDialog = $("#account");
const orderDialog = $("#order");
const pickupDialog = $("#pickup");
const narrow = window.matchMedia("(max-width: 750px)");
const canvas = $("#cup-canvas");
let renderer;
let rendererAttempted = false;
let filter = "All";
let active = null;
let cart = [];
let pickup = {branch:"", time:""};
let toastTimer;
let lastProductId = "";
let studioTrigger;
let studioView = "front";
let studioPhoto = false;
let studioSet = true;
let previousTemperature;
let ratioItem;
let cupAnimation;

let branches = new Map();
let pickupSlots = new Map();
let pendingOrder;
let placingOrder = false;
let lastReceipt;
let currentUser = null;
let authTab = "login";
let authMessage = {text:"", ok:false};
let prefillEmail = "";
let myOrders = [];
let ordersNextCursor = null;
let loadingOrders = false;
const guestReceiptTokens = new Map();
const ACCOUNT_CACHE_KEY = "kro_account_profile";

function isDrink(item) {
  return item?.recipe !== undefined;
}

function menuPhoto(item) {
  return catalogArt.get(item.id)?.shelf ?? IMAGES[item.id];
}

function hotMenuPhoto(item) {
  const art = catalogArt.get(item.id);
  return art?.hot ?? (art?.temperature === "hot" ? menuPhoto(item) : HOT_CUP_PHOTO);
}

function escapeHTML(value) {
  return String(value).replace(/[&<>"']/g, char => ({
    "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"
  })[char]);
}

const revealSelector = ".catalog-intro, .shelf-section h3, .shelf-subtitle, .shelf-row, .story-photo, .story-content, .pickup-story > *";
const scrollReveals = new IntersectionObserver(entries => {
  for (const entry of entries) {
    const visible = entry.isIntersecting;
    entry.target.classList.toggle("scroll-in-view", visible);
  }
}, {rootMargin: "0px 0px -24px 0px", threshold: .07});
function observeReveals(root) {
  for (const element of $$(revealSelector, root)) {
    element.classList.add("scroll-reveal");
    if (element.getBoundingClientRect().top < innerHeight - 24 && element.getBoundingClientRect().bottom > 0) {
      element.classList.add("scroll-in-view");
    }
    scrollReveals.observe(element);
  }
}

const bakehouseGroups = [
  ["Croissants & laminated pastries", [
    "croissant", "pistachio-croissant", "almond-croissant", "pain", "danish",
    "strawberry-danish", "kouign-amann", "roll", "ham-cheese-croissant",
    "mushroom-cheese-croissant", "ube-croissant", "lemon-custard-danish",
    "apple-crumble-danish", "spinach-cheese-danish",
  ]],
  ["Breads & buns", ["chocolate-hazelnut-babka", "ube-cheese-pandesal", "brioche-ensaymada", "pandan-coconut-bun"]],
  ["Cream puffs", ["vanilla-puff", "chocolate-puff", "ube-puff"]],
  ["Cakes & tiramisu", ["tiramisu", "basque-cheesecake", "blueberry-cheesecake", "mango-cheesecake", "pandan-tres-leches"]],
  ["Loaves & tea cakes", ["chocolate-banana-loaf", "lemon-poppy-loaf", "vanilla-madeleines", "brown-butter-financier"]],
  ["Tarts", ["lemon-meringue-tart", "dark-chocolate-tart"]],
  ["Brownies & bars", ["dark-cacao-brownie", "muscovado-blondie"]],
  ["Cookies", ["sea-salt-cookie", "chocolate-chip-cookie", "ube-cookie", "oatmeal-raisin-cookie", "matcha-shortbread", "peanut-butter-cookie"]],
];
const bakehouseShelfById = new Map(
  bakehouseGroups.flatMap(([title, ids]) => ids.map(id => [id, title]))
);
const menuQuery = $("#menu-query");
const searchText = value => value.toLowerCase().normalize("NFD").replace(/\p{Diacritic}/gu, "");

function renderCatalog() {
  if (!products.length) return;
  const words = searchText(menuQuery.value).trim().split(/\s+/).filter(Boolean);
  const matching = products.filter(item => {
    const category = categories[item.category];
    if (!category || (filter !== "All" && filter !== category)) return false;
    const searchable = searchText([item.name, item.description, category, bakehouseShelfById.get(item.id)].join(" "));
    return words.every(word => searchable.includes(word));
  });
  const width = narrow.matches ? 2 : 4;
  const rows = categories.map((category,index) => {
    const selected = matching.filter(item => item.category === index);
    if (!selected.length) return "";
    const byId = new Map(selected.map(item => [item.id, item]));
    const groups = category === "Bakehouse"
      ? [
          ...bakehouseGroups.map(([title, ids]) => [title, ids.map(id => byId.get(id)).filter(Boolean)]),
          ["Other baked goods", selected.filter(item => !bakehouseShelfById.has(item.id))],
        ]
      : [["", selected]];
    const shelves = groups.map(([title, items]) => {
      if (!items.length) return "";
      const rows = [];
      for (let start = 0; start < items.length; start += width) {
        const row = items.slice(start, start + width);
        const cells = row.map(item => {
          const photo = menuPhoto(item);
          const drink = item.category !== 4;
          return `
        <button class="shelf-item" type="button" data-product="${escapeHTML(item.id)}" aria-label="Customize ${escapeHTML(item.name)}, ${money(item.price)}">
          <span class="product-stage"><span class="product-cutout ${drink ? "" : "bake"}">
            ${photo ? `<img src="${photo}" alt="" decoding="async" loading="lazy">` : '<span class="draft-art">Photo pending</span>'}
            ${drink && photo ? `<img class="product-mark" src="${MASTER_MARK}" alt="">` : ""}
          </span></span>
          <span class="product-copy"><span class="item-name">${escapeHTML(item.name)}</span><span class="item-description">${escapeHTML(item.description)}</span><span class="item-price">${money(item.price)}</span></span>
        </button>`;
        }).join("");
        rows.push(`<div class="shelf-row" style="--shelf-count:${row.length}"><div class="shelf-board" aria-hidden="true"><i></i><i></i></div>${cells}</div>`);
      }
      const markup = rows.join("");
      return title ? `<div class="shelf-group"><h4 class="shelf-subtitle">${title}</h4>${markup}</div>` : markup;
    }).join("");
    return `<section class="shelf-section" aria-label="${category}"><h3>${category}</h3>${shelves}</section>`;
  });
  const gallery = $("#catalog-rows");
  $$(revealSelector, gallery).forEach(element => scrollReveals.unobserve(element));
  gallery.innerHTML = rows.join("");
  $("#menu-search-status").textContent = matching.length
    ? matching.length + (matching.length === 1 ? " item" : " items")
    : "No items match. Try another search or category.";
  observeReveals(gallery);
}

function notify(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("shown");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("shown"),3000);
}

function showModal(dialog) {
  $$("dialog[open]").filter(open => open !== dialog).forEach(open => open.close());
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}

function studioPrice() {
  const {item,groups,options:itemOptions,value,quantity} = active;
  const delta = groups.reduce((total,key) => {
    const group = itemOptions[key];
    if (!group) return total;
    if (group.multi) return total + value[key].reduce((sum,index) => sum + group.values[index][1],0);
    return total + group.values[value[key]][1];
  },0);
  return (item.price + delta) * quantity;
}

function ingredientRows(item,value,itemOptions) {
  if (!isDrink(item)) {
    const lines = item.ingredients.map(name => ({
      name: name === "Whole milk" && value.milk !== undefined && itemOptions.milk ? itemOptions.milk.values[value.milk][0]
        : name === "Espresso" && value.shots === 2 ? "Decaf espresso"
        : name === "Espresso" && value.shots === 1 ? "Espresso + extra shot" : name
    }));
    return lines.concat((value.toppings ?? []).map(index => ({name:itemOptions.toppings?.values[index]?.[0] ?? "Topping"})));
  }
  const factor = value.size === 1 ? 4/3 : 1;
  const displacement = value.temperature === 1 ? 1.15 : [1.12,1,.86][value.ice ?? 1];
  const sweetFactor = [.5,1,1.2][value.sweetness ?? 1];
  const lines = item.ingredients.flatMap((name,index) => {
    const amount = baseVolumes[item.recipe][index];
    if (name === "Ice") return [];
    if (name === "Espresso") {
      const volume = Math.round(amount * factor) + (value.shots === 1 ? 30 : 0);
      return [{key:name,name:value.shots === 2 ? "Decaf espresso" : (value.shots === 1 ? "Espresso + extra shot" : name), amount:volume}];
    }
    const liquid = name === "Whole milk" || name === "Water";
    const sweetener = ["Condensed milk","Dark muscovado","Honey","Strawberry purée","Pistachio cream","Strawberry cold foam"].includes(name);
    return [{key:name,name:name === "Whole milk" && itemOptions.milk ? itemOptions.milk.values[value.milk ?? 0][0] : name,
      amount:Math.round(amount * factor * (liquid ? displacement : 1) * (sweetener ? sweetFactor : 1))}];
  });
  (value.toppings ?? []).forEach(index => {
    if (index === 2) lines.push({name:"Cookie crumble", grams:6});
    else lines.push({name:itemOptions.toppings?.values[index]?.[0] ?? "Topping",amount:index === 0 ? 25 : 12});
  });
  return lines;
}

function ingredientColor(name) {
  if (/pistachio/i.test(name)) return "#75813a";
  if (/matcha/i.test(name)) return "#62822b";
  if (/strawberr/i.test(name)) return "#c23251";
  if (/ube/i.test(name)) return "#8247b4";
  if (/espresso|cold brew|cacao|crumble/i.test(name)) return "#6a3d28";
  if (/mango|yuzu|honey|caramel|muscovado/i.test(name)) return "#b86e21";
  if (/milk/i.test(name)) return "#2349bf";
  if (/cream/i.test(name)) return "#aa8961";
  if (/water/i.test(name)) return "#4b83ae";
  return "#4967a3";
}

function renderIngredients(item,value,itemOptions) {
  const lines = ingredientRows(item,value,itemOptions);
  const total = lines.reduce((sum,line) => sum + (line.amount ?? 0),0);
  const panel = $("#ingredient-list");
  const previous = ratioItem === item.id
    ? new Map($$(".ratio-fill",panel).map(bar => [bar.dataset.key, Number(bar.dataset.share)]))
    : new Map();
  ratioItem = item.id;
  panel.classList.toggle("measured",total>0);
  $("#ingredient-basis").hidden = !total;
  $("#ingredient-basis").textContent = "Liquid ratio";
  $(".ingredient-heading h3").textContent = item.draft ? "Draft ingredients" : total ? "Ingredients & ratios" : "Ingredients";
  const animations = [];
  panel.replaceChildren(...lines.map(line => {
    const li = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = line.name;
    li.append(name);
    if (line.amount !== undefined || line.grams) {
      const detail = document.createElement("span");
      detail.className = "ingredient-amount";
      detail.textContent = line.grams ? line.grams + " g" : Math.round(100 * line.amount / total) + "%";
      li.append(detail);
    }
    if (line.amount !== undefined) {
      const track = document.createElement("span");
      track.className = "ratio-track";
      track.setAttribute("aria-hidden","true");
      const fill = document.createElement("span");
      fill.className = "ratio-fill";
      const share = 100 * line.amount / total;
      const key = line.key ?? line.name;
      const initial = previous.get(key) ?? 0;
      fill.dataset.key = key;
      fill.dataset.share = share;
      fill.style.setProperty("--ratio",share + "%");
      fill.style.setProperty("--ingredient",ingredientColor(line.name));
      if (Math.abs(initial - share) > .15) animations.push([fill,initial,share]);
      track.append(fill);
      li.append(track);
    }
    return li;
  }));
  if (!motion.matches) animations.forEach(([bar,from,to],index) => {
    bar.animate([{width:from+"%"},{width:to+"%"}],{
      duration:560,delay:Math.min(index,4)*38,easing:"cubic-bezier(.2,.7,.25,1)",fill:"backwards"
    });
  });
}

function refreshStudio() {
  const {item,groups,options:itemOptions,value,quantity} = active;
  $("#studio-total").textContent = money(studioPrice());
  $("#studio-qty").value = quantity;
  $("#qty-less").disabled = quantity <= 1;
  $("#qty-more").disabled = quantity >= 12;
  $$(".choice",studio).forEach(button => {
    const key = button.dataset.option;
    const index = Number(button.dataset.index);
    const selected = itemOptions[key].multi ? value[key].includes(index) : value[key] === index;
    button.setAttribute("aria-pressed",selected);
  });
  renderIngredients(item,value,itemOptions);
  renderStudioVisual(item,value,itemOptions);
}

function renderStudioVisual(item,value,itemOptions) {
  const beverage = item.category !== 4;
  const art = catalogArt.get(item.id);
  const hot = beverage && (value.temperature === 1 || art?.temperature === "hot");
  const switched = previousTemperature !== undefined && previousTemperature !== hot;
  previousTemperature = hot;
  if (switched && item.id === "cafe-latte") studioPhoto = hot;
  if (beverage && !rendererAttempted) {
    rendererAttempted = true;
    renderer = createCupRenderer(canvas, MASTER_MARK, rotating => {
      $("#rotate-cup").setAttribute("aria-pressed",rotating);
    });
  }
  const isLarge = value.size === 1;
  const showModel = beverage && !!renderer && !studioPhoto;
  const visual = $(".studio-visual");
  visual.classList.toggle("hot-visual",hot);
  visual.classList.toggle("bakehouse-visual",!beverage);
  $(".option-ice",studio)?.toggleAttribute("hidden",hot);

  const photoSource = hot ? hotMenuPhoto(item) : menuPhoto(item);
  const temperatureLabel = hot ? "Hot" : item.category === 3 ? "Blended" : "Iced";
  const photoFrame = $("#preview-drink-photo");
  photoFrame.hidden = !beverage || showModel || !photoSource;
  if (!photoFrame.hidden) {
    const picture = $(".preview-photo-picture",photoFrame);
    if (picture.getAttribute("src") !== photoSource) picture.src = photoSource;
    picture.alt = temperatureLabel + " " + item.name;
    $(".preview-photo-object",photoFrame).dataset.large = isLarge;
    $(".preview-temperature",photoFrame).textContent = temperatureLabel + " photo";
  }
  const pastry = $("#model-fallback");
  pastry.hidden = beverage || !photoSource;
  if (!pastry.hidden) {
    if (pastry.getAttribute("src") !== photoSource) pastry.src = photoSource;
    pastry.alt = item.name;
  }
  $("#draft-product-preview").hidden = showModel || !!photoSource;

  $("#studio-tools").hidden = !beverage;
  $("#rotate-cup").hidden = !showModel;
  const switchVisual = $("#switch-visual");
  switchVisual.hidden = !beverage || !renderer;
  switchVisual.textContent = studioPhoto ? "Show 3D" : "Show photo";
  switchVisual.setAttribute("aria-pressed",String(studioPhoto));
  $$(".view-button[data-view]").forEach(button => button.hidden = !showModel);
  canvas.hidden = !showModel;
  canvas.setAttribute("aria-label",item.name + " in 3D. Use arrow keys to orbit.");
  const guide = $(".size-guide");
  guide.hidden = !showModel || studioView === "top";
  guide.dataset.selected=isLarge ? "16" : "12";
  $("#model-size").textContent = beverage
    ? (itemOptions.size?.values[value.size]?.[0] ?? "Standard") + " selected"
    : (itemOptions.serving?.values[value.serving]?.[0] ?? "Served chilled");
  const hint = $("#model-hint");
  hint.hidden = !beverage;
  hint.textContent = showModel ? "Drag or use the arrow keys to orbit" : "Product photo";
  if (showModel) {
    const toppings = value.toppings ?? [];
    const creamTop = ["seasalt","pistachio-latte","strawberry-latte","matcha-salted-cream","vanilla-cream-cold-brew"].includes(item.id);
    renderer.update({
      image:photoSource, hot, fit:hot ? art?.texture?.hot : art?.texture?.default,
      recipe:item.recipe ?? 0, look:art?.look, large:isLarge,
      milk:value.milk ?? 0, shots:value.shots ?? 0, ice:value.ice ?? 1,
      sweet:value.sweetness ?? 1, creamTop:item.category !== 3 && (creamTop || toppings.includes(0)),
      foam:toppings.includes(0) ? 2 : Number(creamTop),
      drizzle:toppings.includes(1), crumbs:toppings.includes(2)
    });
  } else renderer?.stop();
  if (switched && beverage && !motion.matches) {
    cupAnimation?.cancel();
    const view = showModel ? canvas : photoFrame;
    cupAnimation=view.animate([
      {opacity:.12,transform:"translateY(12px) scale(.955)"},
      {opacity:1,transform:"translateY(0) scale(1)"}
    ],{duration:420,easing:"cubic-bezier(.23,.8,.32,1)"});
  }
}

function openStudio(item,temperature=0) {
  studioPhoto = false;
  studioTrigger=document.activeElement;
  const itemOptions = item.options ?? {};
  const groups = item.groups ?? [];
  const value = Object.fromEntries(groups.map(key => [key, itemOptions[key].multi ? [] : (key === "ice" || key === "sweetness" ? 1 : 0)]));
  if (groups.includes("temperature")) value.temperature=temperature;
  active = {item,groups,options:itemOptions,value,quantity:1};
  previousTemperature = undefined;
  ratioItem = undefined;
  lastProductId = item.id;
  $("#studio-name").textContent = item.name;
  $("#studio-description").textContent = item.description;
  $("#studio-options").innerHTML = groups.map(key => {
    const group = itemOptions[key];
    return `<section class="option-group option-${key} ${["temperature","size","toppings"].includes(key) ? "wide" : ""}"><h3>${escapeHTML(group.label)}</h3><div class="choices">${group.values.map(([name,delta],index) =>
      `<button type="button" class="choice" data-option="${key}" data-index="${index}" aria-pressed="false"><span>${escapeHTML(name)}</span>${delta || key === "size" ? `<small>${delta ? "+" + money(delta) : "Included"}</small>` : ""}</button>`).join("")}</div></section>`;
  }).join("");
  showModal(studio);
  setView("front");
  refreshStudio();
}

function setView(view) {
  studioView=view;
  $(".size-guide").hidden = view === "top" || canvas.hidden;
  $$(".view-button").forEach(button => button.setAttribute("aria-pressed",button.dataset.view === view));
  if (renderer) renderer.view(view);

}

function totalCost() {
  return cart.reduce((total,line) => total + line.total,0);
}

function refreshOrderCount() {
  const count = cart.reduce((total,line) => total + line.quantity,0);
  $$(".order-count").forEach(badge => {
    badge.hidden = count === 0;
    badge.textContent = count;
  });
}

function labelForLine() {
  const {item,groups,options:itemOptions,value} = active;
  return groups.filter(key => key !== "ice" || value.temperature !== 1).flatMap(key => itemOptions[key].multi ? value[key].map(index => itemOptions[key].values[index][0]) : [itemOptions[key].values[value[key]][0]])
    .filter(label => label !== "As served").concat(item.recipe === 2 ? ["Sea-salt cream in recipe"] : []).join(" · ");
}

function orderIcon(name) {
  const paths = {
    bag:'<path d="M5 8h14l1 13H4L5 8Z M9 10V6a3 3 0 0 1 6 0v4"/>',
    pin:'<path d="M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 1 1 14 0Z"/><circle cx="12" cy="10" r="2.4"/>',
    clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    check:'<path d="m5 12 4 4L19 6"/>',
    arrow:'<path d="M4 12h15m-6-6 6 6-6 6"/>',
    copy:'<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
    user:'<circle cx="12" cy="8" r="4"/><path d="M5 20a7 7 0 0 1 14 0"/>'
  };
  const template = document.createElement("template");
  template.innerHTML = `<svg class="order-icon" aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${paths[name]}</svg>`;
  return template.content.firstElementChild;
}

function orderSteps(current) {
  const steps = document.createElement("ol");
  steps.className = "checkout-steps";
  for (const [index, [icon, label]] of [["bag","Bag"],["pin","Pickup"],["check","Review"]].entries()) {
    const step = document.createElement("li");
    if (index === current) step.setAttribute("aria-current", "step");
    if (index < current) step.className = "checkout-step-done";
    step.append(orderIcon(index < current ? "check" : icon), label);
    steps.append(step);
  }
  return steps;
}

function pickupDetail(icon, label, value) {
  const detail = document.createElement("div");
  detail.className = "checkout-detail";
  const copy = document.createElement("span");
  const title = document.createElement("small");
  title.textContent = label;
  const emphasis = document.createElement("strong");
  emphasis.textContent = value;
  copy.append(title, emphasis);
  detail.append(orderIcon(icon), copy);
  return detail;
}

function renderOrder(review = false) {
  if (!cart.length && lastReceipt) {
    renderReceipt(lastReceipt);
    return;
  }
  $("#order-title").textContent = review ? "Pickup order summary" : "Your order";
  const body = $("#order-body");
  body.replaceChildren();
  if (!cart.length) {
    const empty = document.createElement("p");
    empty.className = "cart-empty";
    empty.innerHTML = '<img src="' + IMAGES.croissant + '" alt=""><strong>Your order is empty.</strong><span>Pick a drink or pastry from the shelf.</span><a class="primary" href="#menu" data-shop>Explore the menu</a>';
    body.append(empty);
    return;
  }
  body.append(orderSteps(review ? 2 : 0));
  const list = document.createElement("ul");
  list.className = "cart-list";
  cart.forEach((line,index) => {
    const row = document.createElement("li");
    row.className = "cart-row";
    const thumbnail = document.createElement(line.image ? "img" : "span");
    thumbnail.className = "cart-thumb";
    if (line.image) {
      thumbnail.alt = "";
      thumbnail.src = line.image;
    } else {
      thumbnail.classList.add("draft-art");
      thumbnail.setAttribute("aria-hidden", "true");
    }
    const name = document.createElement("strong");
    name.textContent = line.quantity + " × " + line.name;
    const price = document.createElement("strong");
    price.textContent = money(line.total);
    const choice = document.createElement("p");
    choice.textContent = line.choices;
    choice.hidden = !line.choices;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "delete-line";
    remove.dataset.remove = index;
    remove.textContent = "Remove";
    remove.setAttribute("aria-label","Remove " + line.name);
    row.append(thumbnail,name,price,choice,remove);
    list.append(row);
  });
  const total = document.createElement("p");
  total.className = "cart-view-total";
  const totalLabel = document.createElement("span");
  totalLabel.textContent = isCatalogPreview ? "Total · test order" : "Total · pay at pickup";
  const amount = document.createElement("span");
  amount.textContent = money(totalCost());
  total.append(totalLabel,amount);
  const next = document.createElement("button");
  next.className = "primary";
  next.type = "button";
  next.id = "continue-order";
  next.append("Continue to pickup", orderIcon("arrow"));
  const summary = document.createElement("div");
  summary.className = "cart-summary";
  summary.append(total);
  if(review){
    const details = document.createElement("div");
    details.className = "checkout-details";
    details.append(
      pickupDetail("pin", "Branch", branches.get(pickup.branch)),
      pickupDetail("clock", "Pickup time", pickupSlots.get(pickup.time))
    );
    const buyerNote = document.createElement("p");
    buyerNote.className = "account-note";
    if (currentUser) {
      buyerNote.textContent = `Ordering as ${currentUser.full_name || "signed-in account"} · saved to My Orders.`;
    } else {
      buyerNote.append("Checking out as a guest (no account required). ");
      const signInLink = document.createElement("button");
      signInLink.type = "button";
      signInLink.className = "receipt-copy";
      signInLink.textContent = "Sign in instead";
      signInLink.addEventListener("click", () => {
        authTab = "login";
        authMessage = {text:"", ok:false};
        renderAccountDrawer();
        showModal(accountDialog);
      });
      buyerNote.append(signInLink);
    }
    const status = document.createElement("p");
    status.id = "checkout-status";
    status.setAttribute("role", "status");
    const place = document.createElement("button");
    place.className = "primary";
    place.type = "button";
    place.id = "place-order";
    place.append("Place pickup order", orderIcon("arrow"));
    summary.append(buyerNote, status, place);
    next.textContent = "Edit pickup details";
    next.className = "delete-line checkout-edit";
    summary.prepend(details);
  }
  summary.append(next);
  body.append(list,summary);
}

function openPickup(checkout) {
  if (!branches.size) {
    notify("Pickup is unavailable while the menu is offline.");
    return;
  }
  const form = $("#pickup-form");
  form.dataset.checkout = checkout ? "yes" : "no";
  $(".checkout-steps", form)?.remove();
  if (checkout) form.prepend(orderSteps(1));
  $$('input[type="radio"]',form).forEach(input => { input.checked = input.value === pickup[input.name]; });
  $("#back-to-cart").hidden = !checkout;
  $("#pickup-total").hidden = !checkout;
  $("#pickup-total").textContent = "Order total " + money(totalCost());
  $("#pickup-submit").replaceChildren(checkout ? "Review pickup order" : "Save pickup details", orderIcon("arrow"));
  showModal(pickupDialog);
}

$("#category-nav").innerHTML = ["All",...categories].map((name,index) =>
  `<button type="button" class="filter" data-filter="${name}" aria-pressed="${index === 0}">${name}</button>`).join("");
$("#category-nav").addEventListener("click",event => {
  const button = event.target.closest("[data-filter]");
  if (!button || filter === button.dataset.filter) return;
  filter = button.dataset.filter;
  $$(".filter").forEach(candidate => candidate.setAttribute("aria-pressed",candidate === button));
  renderCatalog();
  if ($(".catalog").getBoundingClientRect().top < 0) $("#menu").scrollIntoView();
});
menuQuery.addEventListener("input", renderCatalog);
$("#catalog-rows").addEventListener("click",event => {
  const button = event.target.closest("[data-product]");
  if (button) openStudio(products.find(item => item.id === button.dataset.product));
});
narrow.addEventListener("change",renderCatalog);

$("#studio-options").addEventListener("click",event => {
  const button = event.target.closest(".choice");
  if (!button || !active) return;
  const key = button.dataset.option;
  const index = Number(button.dataset.index);
  if (active.options[key].multi) {
    const values = active.value[key];
    active.value[key] = values.includes(index) ? values.filter(value => value !== index) : [...values,index];
  } else active.value[key] = index;
  refreshStudio();
});
$("#rotate-cup").addEventListener("click",() => {
  if (renderer) renderer.toggleSpin();
});
$("#switch-visual").addEventListener("click",() => {
  studioPhoto = !studioPhoto;
  refreshStudio();
});
$("#toggle-set").addEventListener("click",() => {
  studioSet = !studioSet;
  $(".studio-visual").classList.toggle("plain-studio",!studioSet);
  $("#toggle-set").setAttribute("aria-pressed",studioSet);
});
studio.addEventListener("close",() => { if (!studio.open) renderer?.stop(); });
const hero = $(".hero");
const heroProducts = $(".hero-products");
const film = $(".film-scene video");
const filmMotion = $(".film-motion");
let filmPaused = motion.matches;
let filmOnscreen = true;
function updateFilm() {
  const show = hero.dataset.hero === "film" && filmOnscreen && !document.hidden;
  if (show && !filmPaused) {
    if (!film.src) film.src = HERO_FILM;
    film.play().catch(() => {
      if (hero.dataset.hero === "film" && film.paused) syncFilmButton();
    });
  } else {
    film.pause();
  }
}
function syncFilmButton() {
  filmMotion.textContent = film.paused ? "Play video" : "Pause video";
  filmMotion.setAttribute("aria-pressed", !film.paused);
}
film.addEventListener("play", syncFilmButton);
film.addEventListener("pause", syncFilmButton);
film.addEventListener("error", syncFilmButton);
filmMotion.addEventListener("click", () => {
  filmPaused = !film.paused;
  updateFilm();
});
motion.addEventListener("change", event => {
  filmPaused = event.matches;
  updateFilm();
});
document.addEventListener("visibilitychange", updateFilm);
new IntersectionObserver(([entry]) => {
  filmOnscreen = entry.intersectionRatio > .08;
  updateFilm();
}, {threshold: .08}).observe(hero);
const heroPieces = {
  daylight:["spanish","croissant"],
  graphic:["ube-frappe","matcha","pain"],
  night:[],
  film:[]
};
function setHero(option) {
  hero.dataset.hero=option;
  updateFilm();
  heroProducts.replaceChildren(...heroPieces[option].map((id,index) => {
    const wrap=document.createElement("span");
    wrap.className="hero-piece hero-piece-"+index;
    const img=new Image();
    img.src=IMAGES[id];
    img.alt="";
    wrap.append(img);
    if (isDrink(products.find(item=>item.id===id))) {
      const mark=new Image();
      mark.src=MASTER_MARK;
      mark.className="hero-drink-mark";
      mark.alt="";
      wrap.append(mark);
    }
    return wrap;
  }));
  $$("[data-hero-option]").forEach(button=>button.setAttribute("aria-pressed",button.dataset.heroOption===option));
}
$(".hero-chooser").addEventListener("click",event=>{
  const button=event.target.closest("[data-hero-option]");
  if(button) setHero(button.dataset.heroOption);
});
const counterProducts = $(".counter-products");
const counterItems = [
  // Center, distance from the bottom, display width, image height.
  {id:"boxes", desktop:[17,39,16,16], phone:[17,68,26,8.5]},
  {id:"hot", desktop:[28,37,13,26], phone:[39,66,23,14], labelSide:"left"},
  {id:"pistachio-latte", desktop:[36.4,41,10.5,19], phone:[18,14.7,27,11.5], labelSide:"above"},
  {id:"spanish", desktop:[44.8,33,13.5,25.5], phone:[27,38.4,29,13], labelSide:"above"},
  {id:"mango", desktop:[55.1,36,12.1,23], phone:[65,41.6,26,13], labelSide:"above"},
  {id:"ube-frappe", desktop:[65.5,37.5,11.4,23.5], phone:[80,14,24,13], labelSide:"above"},
  {id:"strawberry-latte", desktop:[75.5,36,13.5,25], phone:[73,65.5,27,13], labelSide:"right"},
  {id:"pistachio-croissant", desktop:[27.5,24,19,17], phone:[31,59.5,40,12]},
  {id:"strawberry-danish", desktop:[73.5,25,16,16], phone:[66,58,32,11.5], labelSide:"right"},
  {id:"vanilla-puff", desktop:[58.2,20,17,20], phone:[52,27.7,30,13]},
  {id:"kouign-amann", desktop:[19,17,14,13], phone:[16,55,29,9.5]},
  {id:"croissant", desktop:[38,18,18.5,17], phone:[33,33,42,11]},
  {id:"chocolate-puff", desktop:[48.3,23.8,15,18], phone:[20,29.1,24,12]},
  {id:"blueberry-cheesecake", desktop:[67.5,14.6,13,13.5], phone:[82,26.5,28,9.5]},
  {id:"tiramisu", desktop:[81,15,15,15], phone:[51,11.5,38,11.5]}
];
const counterCatalogItem = id => products.find(item => item.id === (id === "hot" ? "seasalt" : id));
function renderCounter() {
  counterProducts.replaceChildren(...counterItems.map((item,index)=>{
  const product = counterCatalogItem(item.id);
  if (!product && item.id !== "boxes") return null;
  const title = product?.name ?? "Bakehouse";
  const action = product ? "Customize " + (item.id === "hot" ? "hot " : "") + title : "Browse Bakehouse";
  const button=document.createElement("button");
  button.type="button";
  button.className="counter-product counter-"+item.id;
  button.setAttribute("aria-label",action);
  button.dataset.counterProduct=item.id;
  button.style.setProperty("--entrance-delay", (index * 235 + 220) + "ms");
  if(item.labelSide) button.dataset.labelSide=item.labelSide;
  for (const [preset, position] of [["wide", item.desktop], ["phone", item.phone]]) {
    const [center, bottom, width, height] = position;
    button.style.setProperty("--" + preset + "-center", center + "%");
    button.style.setProperty("--" + preset + "-bottom", bottom + "%");
    button.style.setProperty("--" + preset + "-width", width + "%");
    button.style.setProperty("--" + preset + "-height", height + "svh");
  }
  const image=new Image();
  image.src=({boxes:COUNTER_BOXES,hot:COUNTER_HOT})[item.id] ?? COUNTER_PLATED[item.id] ?? IMAGES[item.id];
  image.alt="";
  button.append(image);
  const reflection = image.cloneNode();
  reflection.className = "counter-reflection";
  button.append(reflection);
  if(product && isDrink(product)){
    const mark=new Image();
    mark.src=MASTER_MARK;
    mark.className="counter-mark white";
    mark.alt="";
    button.append(mark);
  }
  if(item.id==="hot"){
    const steam=document.createElement("span");
    steam.className="counter-steam";
    steam.setAttribute("aria-hidden","true");
    button.append(steam);
  }
  const caption=document.createElement("span");
  caption.className="counter-caption";
  caption.textContent=title;
  button.append(caption);
  return button;
}).filter(Boolean));
}
counterProducts.addEventListener("click",event=>{
  const choice=event.target.closest("[data-counter-product]")?.dataset.counterProduct;
  if(!choice) return;
  if(choice==="boxes"){
    const bakehouse = $('[data-filter="Bakehouse"]');
    bakehouse.click();
    $("#menu").scrollIntoView();
    bakehouse.focus({preventScroll:true});
    return;
  }
  openStudio(counterCatalogItem(choice),Number(choice==="hot"));
});
const counterMotion = $(".counter-motion");
function setCounterMotion(paused){
  hero.classList.toggle("counter-paused",paused);
  counterMotion.setAttribute("aria-pressed",paused);
  counterMotion.textContent=paused ? "Resume motion" : "Pause motion";
  if(paused){
    hero.style.removeProperty("--window-x");
    hero.style.removeProperty("--window-y");
  }
}
setCounterMotion(motion.matches);
counterMotion.addEventListener("click",()=>setCounterMotion(!hero.classList.contains("counter-paused")));
motion.addEventListener("change",event=>setCounterMotion(event.matches));
hero.addEventListener("pointermove",event=>{
  if(hero.dataset.hero!=="night" || hero.classList.contains("counter-paused") || event.pointerType==="touch")return;
  const bounds=hero.getBoundingClientRect();
  hero.style.setProperty("--window-x",((event.clientX-bounds.left)/bounds.width-.5).toFixed(3));
  hero.style.setProperty("--window-y",((event.clientY-bounds.top)/bounds.height-.5).toFixed(3));
});
hero.addEventListener("pointerleave",()=>{
  hero.style.removeProperty("--window-x");
  hero.style.removeProperty("--window-y");
});
setHero("night");
let queuedHeroMotion = false;
function accelerateCounterEntrance(){
  if(hero.dataset.hero !== "night" || hero.classList.contains("counter-paused")) return;
  const entrances = counterProducts.getAnimations({subtree:true}).filter(animation =>
    animation.animationName === "counter-entrance" && animation.playState === "running"
  );
  const remaining = entrances.reduce((longest, animation) =>
    Math.max(longest, animation.effect.getComputedTiming().endTime - (animation.currentTime ?? 0)), 0
  );
  const rate = remaining / 300;
  for(const animation of entrances){
    if(rate > animation.playbackRate) animation.updatePlaybackRate(rate);
  }
}
function updateHeroDepth(){
  queuedHeroMotion = false;
  if(motion.matches) return;
  const height = hero.offsetHeight;
  const range = Math.max(0, Math.min(window.scrollY, height));
  hero.style.setProperty("--hero-pan", Math.round(range * .11) + "px");
  hero.style.setProperty("--scene-shift", Math.round(range * .10) + "px");
  hero.style.setProperty("--scene-distance", (range / height).toFixed(3));
}
window.addEventListener("scroll", () => {
  if(queuedHeroMotion || motion.matches) return;
  queuedHeroMotion = true;
  requestAnimationFrame(() => {
    updateHeroDepth();
    accelerateCounterEntrance();
  });
}, {passive:true});
window.addEventListener("resize", updateHeroDepth);
requestAnimationFrame(updateHeroDepth);
$("#studio-tools").addEventListener("click",event => {
  const button = event.target.closest("[data-view]");
  if (button) setView(button.dataset.view);
});
$("#qty-less").addEventListener("click",() => { if (active.quantity > 1) { active.quantity--; refreshStudio(); } });
$("#qty-more").addEventListener("click",() => { if (active.quantity < 12) { active.quantity++; refreshStudio(); } });
$("#add-order").addEventListener("click",() => {
  if (placingOrder) return;
  if (cart.length === 25) {
    notify("Your order can have up to 25 lines.");
    return;
  }
  const {item, groups, value} = active;
  const selections = Object.fromEntries(groups.filter(key => key !== "ice" || value.temperature !== 1)
    .map(key => [key, value[key]]));
  cart.push({
    productId:item.id, selections,
    name:item.name, image:value.temperature === 1 ? hotMenuPhoto(item) : menuPhoto(item),
    quantity:active.quantity, choices:labelForLine(), total:studioPrice()
  });
  refreshOrderCount();
  const name = active.item.name;
  studio.close();
  notify(name + " added. View it under Order.");
});
$$(".open-order").forEach(button => button.addEventListener("click",() => {
  renderOrder();
  showModal(orderDialog);
}));
$$(".open-account").forEach(button => button.addEventListener("click",() => {
  authMessage = {text:"", ok:false};
  renderAccountDrawer();
  showModal(accountDialog);
  if (currentUser) fetchMyOrders(false);
}));
$$(".branch-entry").forEach(button => button.addEventListener("click",() => openPickup(false)));
for (const [selector, icon] of [[".open-order","bag"],[".branch-entry","pin"],[".open-account","user"]]) {
  $$(selector).forEach(button => button.prepend(orderIcon(icon)));
}
$("#order-body").addEventListener("click",event => {
  if (placingOrder) return;
  if(event.target.closest("[data-shop]")) orderDialog.close();
  if (event.target.closest("#place-order")) submitOrder();
  const remove = event.target.closest("[data-remove]");
  if (remove) {
    cart.splice(Number(remove.dataset.remove),1);
    refreshOrderCount();
    renderOrder();
    ($(".delete-line",orderDialog) ?? $(".close-dialog",orderDialog)).focus();
  }
  if (event.target.closest("#continue-order")) openPickup(true);
});
$("#back-to-cart").addEventListener("click", () => {
  renderOrder();
  showModal(orderDialog);
  $("#continue-order")?.focus();
});
$("#pickup-form").addEventListener("submit",event => {
  event.preventDefault();
  const checkout = event.currentTarget.dataset.checkout === "yes";
  const selections = new FormData(event.currentTarget);
  pickup = {branch:selections.get("branch"),time:selections.get("time")};
  $(".branch-display").replaceChildren(orderIcon("pin"), "kro. · " + branches.get(pickup.branch));
  pickupDialog.close();
  if (checkout && cart.length) {
    renderOrder(true);
    showModal(orderDialog);
  } else notify("Pickup details updated.");
});

$$(".close-dialog").forEach(button => button.addEventListener("click",() => button.closest("dialog").close()));
$$("dialog").forEach(dialog => dialog.addEventListener("click",event => {
  if (event.target !== dialog) return;
  const bounds = dialog.getBoundingClientRect();
  if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
}));
orderDialog.addEventListener("close",() => {
  if (!orderDialog.open) $("#order-title").textContent = "Your order";
});
studio.addEventListener("close",() => {
  if (!studio.open && !document.querySelector("dialog[open]")) {
    const button = studioTrigger?.isConnected ? studioTrigger : $("[data-product='" + lastProductId + "']");
    if (button) button.focus({preventScroll:true});
  }
});
for(const art of $$("[data-pickup-art]")){
  const item = art.dataset.pickupArt;
  art.src = item === "boxes" ? COUNTER_BOXES : IMAGES[item];
}
observeReveals(document);
loadStore();


async function requestJSON(path, init = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    signal: AbortSignal.timeout(12000),
    ...init,
  });
  let data = null;
  if (response.status !== 204) {
    const text = await response.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = null;
      }
    }
  }
  if (!response.ok) {
    let message = "Review your request and try again.";
    if (data && typeof data.detail === "string") {
      message = data.detail;
    } else if (data && Array.isArray(data.detail) && data.detail.length) {
      message = data.detail.map(entry => entry.msg || "Invalid field").join("; ");
    } else if (response.status === 401) {
      message = "Sign in required or credentials invalid.";
    } else if (response.status === 404) {
      message = "Record not found.";
    } else if (response.status === 503) {
      message = "The local database is unavailable. Try again shortly.";
    }
    const err = new Error(message);
    err.status = response.status;
    throw err;
  }
  return data;
}

function saveAccountProfileCache(user) {
  try {
    if (user) sessionStorage.setItem(ACCOUNT_CACHE_KEY, JSON.stringify(user));
    else sessionStorage.removeItem(ACCOUNT_CACHE_KEY);
  } catch {
    // Ignore storage unavailability in private browsing modes.
  }
}

function readAccountProfileCache() {
  try {
    const raw = sessionStorage.getItem(ACCOUNT_CACHE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function updateAccountButtons() {
  const label = currentUser
    ? (currentUser.full_name ? currentUser.full_name.trim().split(/\s+/)[0] : "My orders")
    : "Account";
  $$(".open-account").forEach(button => {
    button.replaceChildren(orderIcon("user"), label);
    button.setAttribute("aria-label", currentUser ? `Account: ${label}` : "Sign in or create account");
  });
}

async function clearStaleSessionCookie() {
  try {
    await requestJSON("/api/v1/auth/logout", {method: "POST"});
  } catch {
    // Ignore network or already-cleared session errors; local state is still reset.
  }
}

async function fetchMyOrders(append = false) {
  if (loadingOrders) return false;
  loadingOrders = true;
  if (accountDialog?.open) renderAccountDrawer();
  try {
    const params = new URLSearchParams({limit: "20"});
    if (append && ordersNextCursor) params.set("cursor", ordersNextCursor);
    const page = await requestJSON(`/api/v1/me/orders?${params.toString()}`);
    const orders = Array.isArray(page?.orders) ? page.orders : [];
    myOrders = append ? [...myOrders, ...orders] : orders;
    ordersNextCursor = page?.next_cursor ?? null;
    if (!currentUser) {
      currentUser = readAccountProfileCache() ?? {user_id: "", email: "", full_name: "Signed-in account"};
    }
    updateAccountButtons();
    return true;
  } catch (error) {
    if (error.status === 401) {
      const hadCachedSession = Boolean(currentUser || readAccountProfileCache());
      currentUser = null;
      myOrders = [];
      ordersNextCursor = null;
      saveAccountProfileCache(null);
      updateAccountButtons();
      if (hadCachedSession) await clearStaleSessionCookie();
      return false;
    }
    if (accountDialog?.open) {
      authMessage = {text: error.message, ok: false};
    }
    return false;
  } finally {
    loadingOrders = false;
    if (accountDialog?.open) renderAccountDrawer();
  }
}

function formatManilaTime(isoTimestamp) {
  return new Intl.DateTimeFormat("en-PH", {
    timeZone: "Asia/Manila",
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(isoTimestamp));
}

function renderAccountDrawer() {
  const body = $("#account-body");
  if (!body) return;
  body.replaceChildren();
  $("#account-title").textContent = currentUser ? "My account & orders" : "Account";

  if (currentUser) {
    const banner = document.createElement("div");
    banner.className = "account-banner";
    const info = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = currentUser.full_name || "Signed-in account";
    const email = document.createElement("small");
    email.textContent = currentUser.email || "Active local session";
    info.append(name, email);

    const logoutBtn = document.createElement("button");
    logoutBtn.type = "button";
    logoutBtn.className = "delete-line";
    logoutBtn.textContent = "Sign out";
    logoutBtn.addEventListener("click", async () => {
      logoutBtn.disabled = true;
      try {
        await requestJSON("/api/v1/auth/logout", {method: "POST"});
      } catch {
        // Clear local state even if session already expired.
      }
      currentUser = null;
      myOrders = [];
      ordersNextCursor = null;
      pendingOrder = undefined;
      saveAccountProfileCache(null);
      updateAccountButtons();
      authMessage = {text: "Signed out. Guest checkout remains available.", ok: true};
      renderAccountDrawer();
    });
    banner.append(info, logoutBtn);
    body.append(banner);

    if (authMessage.text) {
      const status = document.createElement("p");
      status.className = "account-status" + (authMessage.ok ? " ok" : "");
      status.setAttribute("role", "status");
      status.textContent = authMessage.text;
      body.append(status);
    }

    const heading = document.createElement("h3");
    heading.className = "history-heading";
    heading.textContent = "Your pickup order history";
    body.append(heading);

    if (loadingOrders && !myOrders.length) {
      const loading = document.createElement("p");
      loading.className = "history-meta";
      loading.textContent = "Loading your orders…";
      body.append(loading);
      return;
    }

    if (!myOrders.length) {
      const empty = document.createElement("p");
      empty.className = "account-note";
      empty.textContent = "No pickup orders saved to this account yet. Guest orders do not appear here.";
      body.append(empty);
      return;
    }

    const list = document.createElement("ul");
    list.className = "history-list";
    for (const order of myOrders) {
      const card = document.createElement("li");
      card.className = "history-card";
      const top = document.createElement("div");
      top.className = "history-card-top";
      const branch = document.createElement("strong");
      branch.textContent = order.branch;
      const total = document.createElement("strong");
      total.textContent = money(order.total_cents / 100);
      top.append(branch, total);

      const meta = document.createElement("p");
      meta.className = "history-meta";
      meta.textContent = `Pickup: ${formatManilaTime(order.pickup_at)}`;

      const itemsSummary = document.createElement("p");
      itemsSummary.className = "history-meta";
      itemsSummary.textContent = (order.items ?? [])
        .map(line => {
          const optText = formatSelectedOptions(line.selected_options ?? line.options);
          return `${line.quantity} × ${line.name}${optText ? ` (${optText})` : ""}`;
        })
        .join(", ");

      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "receipt-copy";
      openBtn.textContent = "View saved receipt";
      openBtn.addEventListener("click", async () => {
        openBtn.disabled = true;
        try {
          const fresh = await requestJSON(`/api/v1/orders/${encodeURIComponent(order.order_id)}`);
          lastReceipt = fresh;
          renderReceipt(fresh, {isAccountOrder: true});
          showModal(orderDialog);
        } catch (err) {
          authMessage = {text: err.message, ok: false};
          renderAccountDrawer();
        }
      });

      card.append(top, meta, itemsSummary, openBtn);
      list.append(card);
    }
    body.append(list);

    if (ordersNextCursor) {
      const more = document.createElement("button");
      more.type = "button";
      more.className = "delete-line";
      more.disabled = loadingOrders;
      more.textContent = loadingOrders ? "Loading…" : "Load older orders";
      more.addEventListener("click", () => fetchMyOrders(true));
      body.append(more);
    }
    return;
  }

  const tabs = document.createElement("div");
  tabs.className = "account-tabs";
  for (const [key, label] of [["login", "Sign in"], ["register", "Create account"]]) {
    const tab = document.createElement("button");
    tab.type = "button";
    tab.className = "account-tab";
    tab.textContent = label;
    tab.setAttribute("aria-pressed", String(authTab === key));
    tab.addEventListener("click", () => {
      authTab = key;
      authMessage = {text: "", ok: false};
      renderAccountDrawer();
    });
    tabs.append(tab);
  }
  body.append(tabs);

  const status = document.createElement("p");
  status.className = "account-status" + (authMessage.ok ? " ok" : "");
  status.setAttribute("role", "status");
  status.textContent = authMessage.text;
  body.append(status);

  const form = document.createElement("form");
  form.className = "account-form";

  if (authTab === "register") {
    const nameField = document.createElement("label");
    nameField.className = "account-field";
    nameField.textContent = "Full name";
    const nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.name = "full_name";
    nameInput.required = true;
    nameInput.autocomplete = "name";
    nameInput.placeholder = "Ana Santos";
    nameField.append(nameInput);
    form.append(nameField);
  }

  const emailField = document.createElement("label");
  emailField.className = "account-field";
  emailField.textContent = "Email";
  const emailInput = document.createElement("input");
  emailInput.type = "email";
  emailInput.name = "email";
  emailInput.required = true;
  emailInput.autocomplete = "email";
  emailInput.value = prefillEmail;
  emailInput.placeholder = "you@example.com";
  emailField.append(emailInput);

  const pwField = document.createElement("label");
  pwField.className = "account-field";
  pwField.textContent = "Password";
  const pwInput = document.createElement("input");
  pwInput.type = "password";
  pwInput.name = "password";
  pwInput.required = true;
  pwInput.minLength = 8;
  pwInput.autocomplete = authTab === "register" ? "new-password" : "current-password";
  pwField.append(pwInput);

  const submit = document.createElement("button");
  submit.type = "submit";
  submit.className = "primary";
  submit.textContent = authTab === "register" ? "Create local account" : "Sign in";

  form.append(emailField, pwField, submit);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const formData = new FormData(form);
    const email = String(formData.get("email") || "").trim();
    const password = String(formData.get("password") || "");
    const fullName = String(formData.get("full_name") || "").trim();
    submit.disabled = true;
    status.className = "account-status";
    status.textContent = authTab === "register" ? "Creating account…" : "Signing in…";
    try {
      if (authTab === "register") {
        const created = await requestJSON("/api/v1/auth/register", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({email, full_name: fullName, password}),
        });
        prefillEmail = created.email ?? email;
        authTab = "login";
        authMessage = {text: `Account created for ${prefillEmail}. Sign in below to continue.`, ok: true};
        renderAccountDrawer();
      } else {
        const user = await requestJSON("/api/v1/auth/login", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({email, password}),
        });
        currentUser = {user_id: user.user_id, email: user.email, full_name: user.full_name};
        prefillEmail = user.email ?? "";
        if (!(pendingOrder?.account && pendingOrder.unconfirmed && (!pendingOrder.userId || pendingOrder.userId === currentUser.user_id))) {
          pendingOrder = undefined;
        }
        saveAccountProfileCache(currentUser);
        updateAccountButtons();
        authMessage = {text: "", ok: false};
        await fetchMyOrders(false);
        renderAccountDrawer();
        notify(`Signed in as ${currentUser.full_name || currentUser.email}.`);
      }
    } catch (error) {
      status.className = "account-status";
      status.textContent = error.message;
      submit.disabled = false;
    }
  });

  const guestNote = document.createElement("p");
  guestNote.className = "account-note";
  guestNote.textContent = "Accounts are stored locally in PostgreSQL with salted Argon2id hashes. Guest checkout works without signing in.";
  body.append(form, guestNote);
}

function renderPickupChoices(name, choices) {
  const grid = $(`input[name="${name}"]`).closest(".pickup-grid");
  const radios = choices.map(({code, label}, index) => {
    const wrapper = document.createElement("label");
    const input = document.createElement("input");
    input.type = "radio";
    input.name = name;
    input.value = code;
    input.required = index === 0;
    const text = document.createElement("span");
    text.textContent = label;
    wrapper.append(orderIcon(name === "branch" ? "pin" : "clock"), text, input);
    return wrapper;
  });
  grid.replaceChildren(...radios);
}

async function loadStore() {
  try {
    const menu = await requestJSON("/api/v1/catalog");
    const normalizedProducts = normalizeCatalog(menu);
    if (!normalizedProducts.length) throw new Error("The menu is empty.");
    branches = new Map(menu.branches.map(({code, name}) => [code, name]));
    pickupSlots = new Map(menu.pickup_slots.map(({code, label}) => [code, label]));
    renderPickupChoices("branch", menu.branches.map(({code, name}) => ({code, label:name})));
    renderPickupChoices("time", menu.pickup_slots.map(({code, short_label}) => ({code, label:short_label})));
    products = normalizedProducts;
    isCatalogPreview = products.some(item => item.draft);
    $("#catalog-preview-note").hidden = !isCatalogPreview;
    menuQuery.disabled = false;
    renderCounter();
    renderCatalog();
    // Restore active HttpOnly session silently if already signed in.
    fetchMyOrders(false);
  } catch (error) {
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    status.textContent = "The menu is temporarily unavailable. ";
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "primary";
    retry.textContent = "Try again";
    retry.addEventListener("click", () => {
      retry.disabled = true;
      loadStore();
    });
    status.append(retry);
    $("#catalog-rows").replaceChildren(status);
    console.error("Menu could not load", error);
  }
}

function renderReceipt(receipt, meta = {}) {
  $("#order-title").textContent = "Pickup confirmed";
  const ticket = document.createElement("div");
  ticket.className = "receipt-ticket";
  const when = formatManilaTime(receipt.pickup_at);
  const route = document.createElement("div");
  route.className = "checkout-details";
  route.append(pickupDetail("pin", "Pickup branch", receipt.branch), pickupDetail("clock", "Pickup time", when));

  const itemsList = document.createElement("ul");
  itemsList.className = "receipt-items";
  for (const line of receipt.items ?? []) {
    const li = document.createElement("li");
    li.className = "receipt-item-row";
    const lineTitle = document.createElement("span");
    lineTitle.textContent = `${line.quantity} × ${line.name}`;
    const lineTotal = document.createElement("strong");
    lineTotal.textContent = money((line.quantity * line.unit_price_cents) / 100);
    li.append(lineTitle, lineTotal);
    const optsText = formatSelectedOptions(line.selected_options ?? line.options);
    if (optsText) {
      const optsEl = document.createElement("p");
      optsEl.className = "receipt-item-opts";
      optsEl.textContent = optsText;
      li.append(optsEl);
    }
    itemsList.append(li);
  }

  const payment = document.createElement("div");
  payment.className = "receipt-payment";
  const total = document.createElement("strong");
  total.textContent = money(receipt.total_cents / 100);
  payment.append(isCatalogPreview ? "Test order · no payment" : "Pay at pickup", total);

  const buyerBadge = document.createElement("p");
  buyerBadge.className = "receipt-buyer-badge";
  const isAccountOrder = meta.isAccountOrder ?? Boolean(currentUser && !guestReceiptTokens.has(receipt.order_id));
  buyerBadge.textContent = isAccountOrder
    ? "Saved to your account order history."
    : "Guest pickup · receipt token kept in this browser session.";

  const collection = document.createElement("div");
  collection.className = "receipt-reference";
  const label = document.createElement("p");
  label.textContent = "Show this order reference at pickup";
  const reference = document.createElement("code");
  reference.textContent = receipt.order_id;
  const actions = document.createElement("div");
  actions.className = "receipt-actions";
  const copy = document.createElement("button");
  copy.type = "button";
  copy.className = "receipt-copy";
  copy.append(orderIcon("copy"), "Copy reference");
  const verify = document.createElement("button");
  verify.type = "button";
  verify.className = "receipt-copy";
  verify.textContent = "Verify saved receipt";
  const copyStatus = document.createElement("span");
  copyStatus.setAttribute("role", "status");
  copyStatus.className = "receipt-copy-status";
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(receipt.order_id);
      copyStatus.textContent = "Copied";
    } catch {
      copyStatus.textContent = "Select the reference to copy it.";
    }
  });
  verify.addEventListener("click", async () => {
    verify.disabled = true;
    copyStatus.textContent = "Checking PostgreSQL…";
    try {
      const headers = {};
      const guestToken = guestReceiptTokens.get(receipt.order_id);
      if (guestToken) headers["X-Guest-Receipt-Token"] = guestToken;
      const verified = await requestJSON(`/api/v1/orders/${encodeURIComponent(receipt.order_id)}`, {headers});
      copyStatus.textContent = `Verified (${money(verified.total_cents / 100)} saved)`;
    } catch (error) {
      copyStatus.textContent = error.message;
    } finally {
      verify.disabled = false;
    }
  });
  actions.append(copy, verify);
  collection.append(label, reference, actions, copyStatus);

  const back = document.createElement("a");
  back.className = "primary receipt-back";
  back.href = "#menu";
  back.dataset.shop = "";
  back.append("Back to the shelf", orderIcon("arrow"));

  const badge = document.createElement("span");
  badge.className = "receipt-check";
  badge.append(orderIcon("check"));

  ticket.append(badge, route, itemsList, payment, buyerBadge, collection);
  const nodes = [ticket];
  if (currentUser) {
    const viewHistory = document.createElement("button");
    viewHistory.type = "button";
    viewHistory.className = "delete-line";
    viewHistory.textContent = "View my orders";
    viewHistory.addEventListener("click", () => {
      renderAccountDrawer();
      showModal(accountDialog);
      fetchMyOrders(false);
    });
    nodes.push(viewHistory);
  }
  nodes.push(back);
  $("#order-body").replaceChildren(...nodes);
  back.focus();
}

async function submitOrder() {
  const place = $("#place-order");
  const status = $("#checkout-status");
  const isAccountCheckout = Boolean(currentUser);
  if (!isAccountCheckout && pendingOrder?.account && pendingOrder.unconfirmed) {
    status.textContent = "We could not confirm your earlier account order. Sign in again to check it before placing a new order.";
    return;
  }
  const rawCartShape = {
    branch: pickup.branch,
    slot: pickup.time,
    account: isAccountCheckout,
    items: cart.map(line => ({product_id: line.productId, quantity: line.quantity, options: line.selections})),
  };
  const fingerprint = JSON.stringify(rawCartShape);
  if (pendingOrder?.fingerprint !== fingerprint) {
    pendingOrder = {
      fingerprint,
      account: isAccountCheckout,
      userId: currentUser?.user_id ?? null,
      unconfirmed: false,
      id: crypto.randomUUID(),
      guestToken: isAccountCheckout ? null : generateGuestToken(),
    };
  }
  placingOrder = true;
  const controls = $$("button", $("#order-body"));
  controls.forEach(button => { button.disabled = true; });
  status.textContent = "Placing your order…";
  try {
    const headers = {"Content-Type": "application/json"};
    if (pendingOrder.guestToken) headers["X-Guest-Receipt-Token"] = pendingOrder.guestToken;
    const payload = buildCheckoutPayload(pendingOrder.id, pickup.branch, pickup.time, cart);
    lastReceipt = await requestJSON("/api/v1/orders", {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
    });
    if (pendingOrder.guestToken) {
      guestReceiptTokens.set(lastReceipt.order_id, pendingOrder.guestToken);
    }
    pendingOrder = undefined;
    cart = [];
    refreshOrderCount();
    renderReceipt(lastReceipt, {isAccountOrder: isAccountCheckout});
    showModal(orderDialog);
    if (isAccountCheckout) fetchMyOrders(false);
  } catch (error) {
    if (error.status === 401) {
      await clearStaleSessionCookie();
      const keepUnconfirmedAccount = Boolean(pendingOrder?.account && pendingOrder.unconfirmed);
      currentUser = null;
      myOrders = [];
      ordersNextCursor = null;
      if (!keepUnconfirmedAccount) pendingOrder = undefined;
      saveAccountProfileCache(null);
      updateAccountButtons();
      status.textContent = keepUnconfirmedAccount
        ? "Your session expired before we could confirm your order. Sign in again to check the same order instead of placing a duplicate."
        : "Your session expired. Sign in again to save this to your account, or click Place pickup order again to check out as a guest.";
    } else {
      const isTransportAmbiguous = error instanceof TypeError || error instanceof SyntaxError || error.name === "TimeoutError";
      if (isTransportAmbiguous && pendingOrder) {
        pendingOrder.unconfirmed = true;
      }
      status.textContent = isTransportAmbiguous
        ? "Could not confirm your order. Try placing it again to check the same order."
        : error.message;
    }
  } finally {
    placingOrder = false;
    controls.forEach(button => { button.disabled = false; });
    if (place.isConnected && orderDialog.open) place.focus();
  }
}
