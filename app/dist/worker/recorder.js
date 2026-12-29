import { createInterface } from "node:readline";
// client/src/world/motion.ts
function inTransit(body) {
	return !!body.frames && body.index !== void 0 && !!body.destination;
}
function intersects(a, b) {
	return Math.abs(a.x - b.x) < 42 && Math.abs(a.y - b.y) < 32;
}
function trace(start, path, pace, jumps) {
	const steps = path.slice();
	if (jumps?.launch) steps.unshift(...jumps.leave ?? [], jumps.launch);
	if (jumps?.enter) steps.push(...jumps.enter);
	if (jumps?.landing) steps.push(jumps.landing);
	const walker = {
		x: start.x,
		y: start.y,
		path: steps,
		distance: 0
	};
	const frames = [];
	while (walker.path.length) {
		const jump = walker.path[0].jump ? walker.path[0] : null;
		advance(walker, 40, jump ? 190 : pace);
		frames.push({
			x: walker.x,
			y: walker.y,
			direction: walker.direction,
			distance: walker.distance,
			jump
		});
	}
	return frames;
}
function conflict(frames, others, delay) {
	for (const other of others) {
		const end = Math.max(frames.length, other.frames.length - other.index - delay);
		for (let i = 0; i < end; i++) {
			const a = frames[Math.min(i, frames.length - 1)];
			const b = other.frames[other.index + i + delay] ?? other.destination;
			if (other.perched && i + delay + other.index >= other.frames.length) break;
			if (!a.jump && !b.jump && intersects(a, b)) return b;
		}
	}
	return null;
}
function planTrip(plan, start, end, people, pace, jumps = null) {
	const fixed = [], traffic = [];
	for (const p of people) {
		if (p.edge) fixed.push(p.edge);
		if (!("x" in p) || inTransit(p)) {
			traffic.push(p);
			if (!p.perched) fixed.push(p.destination);
			if (p.seat) fixed.push(p.seat);
		} else fixed.push(p);
	}
	const origin = jumps?.launch ?? start;
	const path = plan.route(origin, end, fixed);
	if (!path) return null;
	const frames = trace(start, path, pace, jumps);
	const blocked = conflict(frames, traffic, 0);
	if (!blocked) return frames;
	const alternate = plan.route(origin, end, [...fixed, blocked]);
	if (alternate) {
		const passing = trace(start, alternate, pace, jumps);
		if (passing.length < frames.length + 30 && !conflict(passing, traffic, 0)) return passing;
	}
	for (let delay = 4; delay <= 100; delay += 4) {
		if (traffic.some((other) => other.frames.slice(other.index, other.index + delay).some((p) => intersects(p, start)))) break;
		if (!conflict(frames, traffic, delay)) {
			const hold = {
				x: start.x,
				y: start.y,
				distance: 0
			};
			return [...Array(delay).fill(hold), ...frames];
		}
	}
	return null;
}
function advance(body, dt, pace) {
	const path = body.path;
	if (!path.length) return;
	const next = path[0];
	const dx = next.x - body.x, dy = (next.y - body.y) * 1.32;
	const remaining = Math.hypot(dx, dy);
	const beyond = path[1];
	const ux = beyond ? beyond.x - next.x : 0, uy = beyond ? (beyond.y - next.y) * 1.32 : 0;
	const turn = dx * ux + dy * uy < .72 * remaining * Math.hypot(ux, uy);
	const limit = path.length === 1 ? Math.max(16, Math.sqrt(remaining * 680)) : turn ? Math.max(48, Math.sqrt(remaining * 840)) : pace;
	body.speed = Math.min(pace, limit, (body.speed || 0) + dt * .45);
	const travelled = Math.min(remaining, body.speed * dt / 1e3);
	if (remaining > 0) {
		body.direction = Math.abs(dx) > Math.abs(dy) ? dx > 0 ? "east" : "west" : dy > 0 ? "south" : "north";
		body.x += dx * travelled / remaining;
		body.y += (next.y - body.y) * travelled / remaining;
		body.distance = (body.distance || 0) + travelled;
	}
	if (remaining <= travelled) {
		body.x = next.x;
		body.y = next.y;
		path.shift();
		if (!path.length) body.speed = 0;
	}
}
// client/src/model/helper.ts
var defaultStaffLooks = {
	"staff:janitor": 155552,
	"staff:hr": 84349,
	"staff:accounting": 199481
};
var accountantLook = defaultStaffLooks["staff:accounting"];
// client/src/world/anchors.ts
var left = 1158;
var egg = {
	x: 31,
	y: 75
};
var seats = [{
	x: 15,
	y: 287
}, {
	x: 56,
	y: 297
}];
function seat({ x, y }, purpose, pose) {
	return {
		x: left + x * 2,
		y: y * 2,
		pose,
		purpose
	};
}
var balconySpots = [
	seat(egg, "swing", "swing"),
	{
		x: 1269,
		y: 211,
		purpose: "air"
	},
	seat({
		x: 36,
		y: 155
	}, "hammock", "hammock"),
	{
		x: 1203,
		y: 402,
		purpose: "smoke"
	},
	{
		x: 1276,
		y: 406,
		purpose: "air"
	},
	seat(seats[0], "terrace", "chair-left"),
	seat(seats[1], "terrace", "chair-right")
];
var counters = [{
	id: "janitor",
	x: 54,
	look: defaultStaffLooks["staff:janitor"],
	label: "Janitor"
}, {
	id: "hr",
	x: 348,
	look: defaultStaffLooks["staff:hr"],
	label: "Manager"
}];
var doors = [994, 1062];
var washroomTop = (height) => height - 139;
function sofaSpots(height) {
	const spots = [];
	function row(xs, y, purpose = "sofa") {
		for (const x of xs) spots.push({
			x,
			y,
			pose: "sofa",
			purpose
		});
	}
	row([773, 826], 226);
	row([765, 841], 431, "demo");
	const top = washroomTop(height);
	for (const { x, y } of readingRows(top)) row([x + 45, x + 116], y + 30, "rest");
	row([744, 805], top + 31, "rest");
	return spots;
}
function* readingRows(top) {
	for (let y = 595, i = 0; y < top - 110; y += 104, i++) yield {
		x: i % 2 ? 893 : 727,
		y,
		i
	};
}
var riseTime = (pose) => pose === "hammock" ? 850 : 460;
// client/src/model/petNames.ts
var defaultPetNames = {
	cat: "Mochi",
	dog: "Biscuit"
};
// client/src/model/actions.ts
var labels = {
	desk: "At desk",
	returning: "Returning to desk",
	waiting: "Waiting at desk",
	coffee: "Getting coffee",
	books: "Browsing the bookshelf",
	chat: "Chatting in the lounge",
	meeting: "At the meeting table",
	arcade: "Playing an arcade game",
	demo: "Watching a demo",
	restroom: "Visiting the restroom",
	sofa: "Relaxing in the lounge",
	rest: "Taking a breather",
	swing: "Relaxing in the hanging chair",
	air: "Getting fresh air",
	hammock: "Resting in the hammock",
	smoke: "Taking a balcony smoke break",
	terrace: "Sitting on the terrace",
	building: "Playing a building game",
	video: "Watching a cat video",
	web: "Browsing the web",
	puzzle: "Playing a puzzle game",
	article: "Reading an article"
};
function describe(action, cat = defaultPetNames.cat) {
	switch (action.kind) {
		case "desk": return labels.desk;
		case "walk": return labels.returning;
		case "spot":
		case "await-owner": return labels[action.spot];
		case "visit": return (action.replay ? "Replay · " : "") + (action.assignment === "receive" ? "Receiving assignment from " : action.assignment === "report" ? "Reporting back to " : action.delegate ? "Delegating to " : "Coordinating with ") + action.name;
		case "care": return careLabel(action.task, cat) ?? "";
		case "social": return action.title;
	}
}
function purpose(action) {
	return action?.kind === "spot" || action?.kind === "await-owner" ? action.spot : void 0;
}
new Map(Object.entries(labels).map(([key, value]) => [value, key]));
function careLabel(kind, name = defaultPetNames.cat) {
	switch (kind) {
		case "lap": return "Keeping " + name + " cozy";
		case "attention": return "Distracted by " + name;
		case "pet": return "Petting " + name;
		case "fetch": return "Bringing food to " + name;
		case "pour": return "Filling " + name + "’s bowl";
	}
}
// client/src/sim/person.ts
function createPerson(info, slot, desk, wait) {
	return {
		id: info.id,
		info,
		slot,
		x: desk.px,
		y: desk.py,
		direction: "north",
		path: [],
		spot: -1,
		action: { kind: "desk" },
		wait,
		atDesk: true,
		ownerWait: false,
		meetingSeat: -1,
		justArrived: true,
		destination: {
			x: desk.px,
			y: desk.py
		},
		frames: null,
		index: 0,
		seat: null,
		edge: null,
		door: null,
		leaving: null,
		care: null,
		visit: null,
		social: null,
		holding: false,
		meetingStanding: false,
		retryAt: 0,
		departure: 0
	};
}
function isAvailable(p, use) {
	if (!p?.info || p.care || p.ownerWait) return false;
	if (p.slot === -1) return use === "greeting" && p.action.kind === "spot" && !p.atDesk && !p.path.length;
	if (use === "visit") return !!p.atDesk && !p.path.length;
	if (p.visit) return false;
	if (use === "care") return !!p.atDesk && !p.path.length && ["idle", "busy"].includes(p.info.state);
	if (p.info.state !== "idle" || p.info.intern || p.info.handoff) return false;
	if (use === "break") return p.info.scheduled !== false && !p.door && !p.leaving;
	const spot = purpose(p.action);
	return !p.path.length && !p.social && (p.atDesk || spot === "coffee" || spot === "sofa");
}
function followRoute(body, kind) {
	const frames = body.frames;
	if (!frames) return false;
	const step = frames[body.index++];
	if (kind === "person" || kind === "janitor") body.holding = !step.direction;
	if (kind === "dog") body.moving = !!step.direction;
	if (kind === "cat") body.path[0] = step.jump ?? body.destination;
	if (step.direction || kind !== "janitor") {
		body.x = step.x;
		body.y = step.y;
		body.distance = step.distance;
		if (step.direction) body.direction = step.direction;
	}
	return body.index === frames.length;
}
// client/src/sim/scheduling.ts
function schedule({ actors, clock, assignments, onFloor, pets, catMotion, plan, persistent, spots, reservations, companion, visitStep, breaks, obstacles, needsOwner, sendToSpot, returnToDesk, janitor, staff, cat, dog, care, studioIdleWait, settleDirection }) {
	const people = [...actors.values()].filter((a) => onFloor(a.info));
	const greeting = (p) => pets.dog && companion.hold(p) || pets.cat && (p.care !== null || !!cat.frames && catMotion.visitor === p.id);
	if (pets.cat) catMotion.prepare(clock, {
		plan,
		persistent,
		spots
	}, [...people, ...reservations()], pets.dog ? companion.invitation : null, pets.dog ? dog.friend : null);
	const visiting = visitStep(people);
	breaks.step(people, spots, clock, obstacles(), (p) => visiting.has(p) || needsOwner(p.info) || companion.hold(p) || assignments.jobs.has(p.id) || people.some((other) => other.visit?.host === p.id));
	for (const actor of people) {
		if (actor.info.state === "idle" && !actor.care && !companion.hold(actor) && !actor.social && !assignments.jobs.get(actor.id)?.finished && !visiting.has(actor) && !actor.ownerWait && !actor.path.length && clock >= actor.wait) sendToSpot(actor);
		if (!actor.path.length) continue;
		if (actor.leaving) {
			if (clock - actor.leaving.at < riseTime(actor.leaving.pose)) continue;
			Object.assign(actor, actor.leaving.edge);
			actor.leaving = null;
		}
		if (!actor.frames && clock >= actor.retryAt) {
			const others = people.filter((p) => p !== actor);
			others.push(...obstacles());
			const start = actor.door ?? actor;
			if (actor.door && others.some((p) => intersects(p, start))) continue;
			actor.frames = planTrip(plan, start, actor.destination, others, 86 + actor.info.look % 21);
			if (actor.frames) {
				actor.edge = null;
				actor.door = null;
			}
			if (!actor.frames && persistent && !actor.atDesk && actor.info.state === "idle" && !actor.ownerWait && !actor.visit && !actor.care && clock - actor.departure > 6e3) {
				returnToDesk(actor);
				continue;
			}
			actor.holding = !actor.frames;
			actor.index = 0;
			actor.retryAt = clock + 760;
		}
	}
	if (staff.actors.size) staff.reserve(plan, spots, [...people, ...obstacles()], clock, greeting);
	janitor.step(plan, [
		...people,
		...staff.actors.values(),
		...pets.cat ? [cat] : [],
		...pets.dog ? [dog] : []
	], clock, staff.actors.size ? spots : void 0, greeting);
	const keeper = janitor.reservations[0];
	staff.advance(clock, settleDirection);
	const arrived = pets.cat && catMotion.advance();
	for (const actor of people) {
		if (!actor.path.length || !actor.frames) continue;
		if (keeper && intersects(keeper, actor.frames[actor.index]) && !intersects(keeper, actor)) {
			actor.frames = null;
			actor.holding = true;
			actor.retryAt = clock + 160;
			continue;
		}
		if (followRoute(actor, "person")) {
			actor.frames = null;
			actor.seat = null;
			actor.path = [];
			const seat = spots[actor.spot];
			if (catMotion.following === actor.id) {
				cat.mode = "idle";
				cat.activity = "Watching the bustle";
			}
			if (seat) {
				actor.x = seat.x;
				actor.y = seat.y;
			}
			actor.wait = actor.ownerWait ? 1e400 : clock + studioIdleWait();
			if (actor.action.kind === "walk") actor.action = { kind: "desk" };
			settleDirection(actor, true);
			if (actor.visit) {
				const host = actors.get(actor.visit.host);
				actor.direction = host && actor.x < host.x ? "east" : "west";
				if (actor.visit.assignment) actor.visit.arrived = clock;
				actor.visit.until = clock + 3400;
			}
		}
	}
	if (pets.dog) companion.step(plan, [
		...people,
		...staff.actors.values(),
		...pets.cat ? [cat] : [],
		...janitor.reservations
	], clock, pets.cat ? cat : null, !!care.request, pets.cat && cat.frames ? catMotion.visitor : null);
	if (arrived) care.arrive(catMotion.visitor, plan, [...people, ...reservations()], clock);
}
var tools_default = {
	read: {
		"operations": "read read_file list_directory list_files notebookread read_mcp_resource",
		"station": [
			"page",
			"page",
			"File read"
		]
	},
	search: {
		"operations": "grep glob search_files search_code file_search",
		"station": [
			"search",
			"point",
			"File search"
		]
	},
	edit: {
		"operations": "edit write multiedit notebookedit apply_patch write_file edit_file",
		"station": [
			"code",
			"type",
			"File edit"
		]
	},
	web: {
		"operations": "websearch webfetch web_search web_search_call web_run search_web",
		"station": [
			"compare",
			"page",
			"Web lookup"
		]
	},
	image: {
		"operations": "view_image imagegen image_gen image_generation_call generate_image",
		"station": [
			"landscape",
			"pen",
			"Image tool"
		]
	},
	browser: {
		"operations": "browser_click browser_navigate browser_snapshot take_screenshot",
		"station": [
			"layout",
			"point",
			"Browser tool"
		]
	},
	audio: {
		"operations": "generate_audio music_composition text_to_speech",
		"station": [
			"wave",
			"mix",
			"Audio tool"
		]
	},
	plan: {
		"operations": "todowrite update_plan taskcreate taskupdate enterplanmode exitplanmode",
		"station": [
			"board",
			"point",
			"Planning tool"
		]
	},
	delegate: {
		"operations": "agent task spawn_agent send_message sendmessage followup_task",
		"station": [
			"call",
			"call",
			"Agent coordination"
		]
	},
	wait: {
		"operations": "wait_agent wait_for_agent wait_for_task taskoutput",
		"station": [
			"network",
			"point",
			"Agent wait"
		]
	},
	question: {
		"operations": "askuserquestion ask_user_question request_user_input request_user_input_async",
		"station": [
			"notes",
			"point",
			"Input request"
		]
	},
	test: {
		"operations": "run_tests run_test",
		"station": [
			"checks",
			"tap",
			"Test command"
		]
	},
	build: {
		"operations": "run_build",
		"station": [
			"build",
			"tap",
			"Build command"
		]
	},
	git: {
		"operations": "",
		"station": [
			"nodes",
			"point",
			"Git command"
		]
	},
	terminal: {
		"operations": "",
		"station": [
			"shell",
			"type",
			"Shell command"
		]
	},
	code: {
		"operations": "",
		"station": [
			"code",
			"type",
			"Code execution"
		]
	},
	execution_wait: {
		"operations": "",
		"station": [
			"trace",
			"dial",
			"Execution wait"
		]
	},
	poll: {
		"operations": "write_stdin",
		"station": [
			"shell",
			"type",
			"Terminal input or poll"
		]
	},
	recall: {
		"operations": "mem_search work_state_read work_state_write",
		"station": [
			"page",
			"page",
			"Project memory"
		]
	},
	message: {
		"operations": "send_message_to_user_async",
		"station": [
			"call",
			"call",
			"User update"
		]
	},
	tool: {
		"operations": "",
		"station": [
			"trace",
			"dial",
			"Other tool"
		]
	}
};
// client/src/model/stations.ts
var roles = {
	dev: [
		"code",
		"type",
		"Editing code"
	],
	design: [
		"layout",
		"pen",
		"Laying out a screen"
	],
	analyst: [
		"bars",
		"dial",
		"Comparing charts"
	],
	manager: [
		"board",
		"point",
		"Organizing tasks"
	],
	flex: [
		"notes",
		"type",
		"Taking notes"
	],
	art: [
		"landscape",
		"pen",
		"Painting a scene"
	],
	animation: [
		"frames",
		"scrub",
		"Scrubbing keyframes"
	],
	audio: [
		"mix",
		"mix",
		"Adjusting the mix"
	],
	qa: [
		"checks",
		"tap",
		"Checking test cases"
	],
	ops: [
		"network",
		"tap",
		"Monitoring servers"
	],
	writer: [
		"page",
		"type",
		"Drafting copy"
	],
	research: [
		"citations",
		"page",
		"Reading sources"
	],
	security: [
		"scan",
		"tap",
		"Inspecting signals"
	],
	game: [
		"map",
		"pad",
		"Testing a level"
	],
	tools: [
		"nodes",
		"point",
		"Connecting tools"
	]
};
var actions = Object.fromEntries(Object.entries(tools_default).map(([kind, row]) => [kind, row.station]));
var variants = {
	design: { image: ["icon", "pen"] },
	art: { image: ["portrait", "pen"] },
	animation: { image: ["walk", "scrub"] },
	analyst: { read: ["bars", "dial"] },
	ops: { build: ["deploy", "tap"] },
	writer: { edit: ["dialogue", "type"] },
	qa: { test: ["input", "pad"] },
	game: { test: ["stats", "dial"] },
	security: { read: ["access", "point"] },
	tools: { image: ["mesh", "dial"] }
};
function stationFor(role = "flex", kind) {
	const action = kind && Object.hasOwn(actions, kind) ? actions[kind] : null;
	if (!action) {
		const [screen, gesture, label] = roles[role] ?? roles.flex;
		return {
			screen,
			gesture,
			label
		};
	}
	const [screen, gesture] = variants[role]?.[kind] ?? action;
	return {
		screen,
		gesture,
		label: action[2]
	};
}
function working(actor) {
	return actor?.atDesk && !actor.path.length && !actor.care && !actor.ownerWait && actor.info?.state === "busy";
}
// client/src/world/staffRooms.ts
var custodian = {
	id: "staff:janitor",
	developer: "Janitor",
	look: counters[0].look,
	project: "",
	provider: "Studio",
	state: "idle"
};
var officeStaff = [{
	id: "staff:hr",
	developer: "HR",
	look: counters[1].look
}, {
	id: "staff:accounting",
	developer: "Accountant",
	look: accountantLook
}].map((member) => ({
	...member,
	project: "",
	provider: "Studio",
	state: "idle"
}));
var studioRooms = [
	{
		id: "hr",
		x: 1236,
		y: 654,
		w: 208,
		h: 135,
		entry: "left"
	},
	{
		id: "janitor",
		x: 1236,
		y: 790,
		w: 208,
		h: 107,
		entry: "front"
	},
	{
		id: "accounting",
		x: 1446,
		y: 654,
		w: 206,
		h: 243,
		entry: "front"
	}
];
function flexRooms(top) {
	return [
		{
			id: "janitor",
			x: 54,
			y: top - 5,
			w: 208,
			h: 107,
			entry: "right"
		},
		{
			id: "hr",
			x: 336,
			y: top - 33,
			w: 142,
			h: 135,
			entry: "left"
		},
		{
			id: "accounting",
			x: 480,
			y: top - 33,
			w: 144,
			h: 135,
			entry: "right"
		}
	];
}
function staffDesk(room) {
	const tall = room.h > 150;
	return {
		x: Math.floor(room.w / 2) - (room.id === "accounting" && !tall ? 6 : 0),
		y: tall ? 124 : 81,
		width: tall ? 126 : room.w > 180 ? 102 : 88
	};
}
function staffExit(room) {
	const { x, y } = staffDesk(room);
	const point = (dx, dy) => ({
		x: room.x + dx,
		y: room.y + dy
	});
	const home = point(x, y);
	if (room.entry === "front") return {
		home,
		via: [
			point(180, 102),
			point(181, 153),
			point(x, 155)
		],
		door: point(x, room.h + 6)
	};
	const right = room.entry === "right";
	return {
		home,
		via: [point(right ? room.w - 20 : 23, 66)],
		door: point(right ? room.w + 22 : -30, 78)
	};
}
// client/src/sim/staffMotion.ts
var stops$1 = [
	"coffee",
	"chat",
	"air",
	"books",
	"arcade"
];
function createStaffMotion() {
	const actors = /* @__PURE__ */ new Map();
	const routes = /* @__PURE__ */ new Map();
	function layout(persistent, top, accounting, clock, looks = {}) {
		const rooms = persistent ? studioRooms : flexRooms(top);
		for (const [index, info] of officeStaff.entries()) {
			const room = rooms.find((r) => "staff:" + r.id === info.id);
			if (room.id === "accounting" && !accounting) {
				actors.delete(info.id);
				routes.delete(info.id);
				continue;
			}
			const route = staffExit(room);
			const old = routes.get(info.id);
			const look = looks[info.id] ?? info.look;
			if (old && old.home.x === route.home.x && old.home.y === route.home.y) {
				actors.get(info.id).info.look = look;
				continue;
			}
			routes.set(info.id, {
				...route,
				next: index
			});
			const person = createPerson({
				...info,
				look,
				task: "",
				health: {},
				work: stationFor(void 0)
			}, -1, {
				px: route.home.x,
				py: route.home.y
			}, clock + (index ? 35e3 : 7500));
			person.direction = "south";
			actors.set(info.id, person);
		}
	}
	function reserve(plan, spots, others, now, held) {
		for (const p of actors.values()) {
			if (p.frames || now < p.wait || held(p)) continue;
			const route = routes.get(p.id);
			const { home, door, via, next } = route;
			const traffic = others.filter((o) => o !== p);
			p.wait = now + 1400;
			const taken = (point) => traffic.some((o) => intersects(point, o.frames && o.destination ? o.destination : o));
			if (taken(door)) continue;
			if (p.atDesk) for (let i = 0; i < stops$1.length && !p.frames; i++) {
				const choice = (next + i) % stops$1.length;
				for (const [index, stop] of spots.entries()) {
					if (stop.purpose !== stops$1[choice] || stop.pose || taken(stop)) continue;
					const walk = planTrip(plan, p, stop, traffic, 98, {
						launch: door,
						leave: via
					});
					if (!walk?.length) continue;
					p.frames = walk;
					p.destination = stop;
					p.action = {
						kind: "spot",
						spot: stop.purpose
					};
					p.spot = index;
					route.next = (choice + 1) % stops$1.length;
					break;
				}
			}
			else {
				p.frames = planTrip(plan, p, door, traffic, 98, {
					enter: [...via].reverse(),
					landing: home
				});
				if (p.frames) {
					p.destination = home;
					p.action = {
						kind: "walk",
						to: "desk"
					};
					p.spot = -1;
				}
			}
			if (!p.frames) continue;
			p.path = [p.destination];
			p.index = 0;
			p.atDesk = false;
		}
	}
	function advance(now, settle) {
		for (const p of actors.values()) {
			if (!p.frames || !followRoute(p, "person")) continue;
			p.path = [];
			p.atDesk = p.spot === -1;
			if (p.atDesk) p.action = { kind: "desk" };
			settle(p, true);
			if (p.atDesk) p.direction = "south";
			p.wait = now + (p.atDesk ? 43e3 : 22e3);
		}
	}
	return {
		actors,
		layout,
		reserve,
		advance
	};
}
var friendships_default = {
	cat: {
		"pet": 2,
		"pour": 3,
		"lap": 1,
		"attention": 0,
		"follow": 0
	},
	dog: {
		"scratch": 2,
		"shake": 1
	},
	maximum: 12,
	step: 28800,
	pairGain: 2,
	games: {
		"rally": {
			"points": 0,
			"title": "Ball game",
			"verb": "Playing ball with",
			"duration": 6400
		},
		"boop": {
			"points": 2,
			"title": "Nose touches",
			"verb": "Touching noses with",
			"duration": 5100
		},
		"highFive": {
			"points": 4,
			"title": "High fives",
			"verb": "High-fiving",
			"duration": 5600
		},
		"butterfly": {
			"points": 8,
			"title": "Butterfly chase",
			"verb": "Chasing a butterfly with",
			"duration": 7600
		},
		"snuggle": {
			"points": 12,
			"title": "Shared naps",
			"verb": "Napping with",
			"duration": 11e3
		}
	},
	warmup: [
		"rally",
		"boop",
		"highFive",
		"rally",
		"butterfly",
		"boop"
	],
	rotation: [
		"snuggle",
		"highFive",
		"butterfly",
		"rally",
		"boop"
	],
	activities: {
		"coffee": {
			"like": "Coffee",
			"label": "Coffee tasting"
		},
		"books": {
			"like": "Books",
			"label": "Book club"
		},
		"cards": {
			"like": "Card games",
			"label": "Card game"
		},
		"sketch": {
			"like": "Drawing",
			"label": "Sketch swap"
		},
		"trivia": {
			"like": "Puzzles",
			"label": "Team trivia"
		}
	},
	tasteOrder: [
		"coffee",
		"sketch",
		"books",
		"trivia",
		"cards"
	],
	moments: [
		{
			"points": 2,
			"id": "wave",
			"weight": 2,
			"label": "Friendly wave"
		},
		{
			"points": 4,
			"id": "five",
			"weight": 2,
			"label": "High five"
		},
		{
			"points": 6,
			"id": "plane",
			"weight": 2,
			"label": "Paper plane"
		},
		{
			"points": 8,
			"id": "dance",
			"weight": 1,
			"label": "Dance duo"
		},
		{
			"points": 12,
			"id": "selfie",
			"weight": 1,
			"label": "Best-friend selfie"
		}
	]
};
// client/src/model/moments.ts
var moments = friendships_default.moments;
function unlocked(score) {
	return moments.filter((m) => score >= m.points);
}
var quietWeight = 4;
function planMoments(guests, linkFor, previous = /* @__PURE__ */ new Set(), random = Math.random) {
	const plans = guests.map(() => []);
	for (let i = 0; i + 1 < guests.length; i++) {
		const a = guests[i], b = guests[i + 1];
		const link = linkFor(a.key, b.key);
		if (!link) continue;
		const choices = unlocked(link.score);
		const pool = choices.filter(({ id }) => !previous.has(id) && (choices.length === 1 || id !== link.lastGesture) && !plans[i].some((m) => m.id === id)).flatMap(({ id, weight }) => Array(weight).fill(id));
		if (!pool.length) continue;
		const draw = Math.floor(random() * (pool.length + quietWeight));
		if (draw >= pool.length) continue;
		const id = pool[draw];
		const gap = b.p.x - a.p.x;
		const at = ((guests.length === 2 ? random() < .4 : i === 1) ? 6e3 : 1400) + Math.floor(random() * 700);
		plans[i].push({
			id,
			at,
			side: 1,
			gap
		});
		plans[i + 1].push({
			id,
			at,
			side: -1,
			gap
		});
	}
	return plans;
}
function momentAt(social, clock) {
	if (!social?.moments || social.since == null) return null;
	const age = clock - social.since;
	const scene = social.moments.find((m) => age >= m.at && age < m.at + 3600);
	if (!scene) return null;
	return {
		...scene,
		t: age - scene.at
	};
}
function socialLabel(social, clock, activity) {
	const scene = momentAt(social, clock);
	return scene ? moments.find((m) => m.id === scene.id)?.label ?? activity : (social.since == null ? "Joining " : "") + activity;
}
// client/src/model/breaks.ts
var activities = friendships_default.activities;
function affinity(a, b, kind, score = 0) {
	const shared = a.likes.filter((x) => b.likes.includes(x));
	return (a.department === b.department ? 5 : 0) + shared.length * 3 + (shared.includes(kind) ? 3 : 0) + score / 3;
}
// client/src/sim/breaks.ts
var member = (p) => p.info.employee ?? "";
var edge = (a, b) => a < b ? a + "|" + b : b + "|" + a;
var free = (p) => isAvailable(p, "break");
function createBreaks({ startWalk, settleDirection, returnToDesk }, random = Math.random) {
	let profiles = {}, links = /* @__PURE__ */ new Map(), group = null, pending = null, next = 9e3, round = 0;
	const last = /* @__PURE__ */ new Map();
	let lastKind;
	const lastMoves = /* @__PURE__ */ new Set();
	const lastByPair = /* @__PURE__ */ new Map();
	let invitation = null;
	function invite(a, b, people, now) {
		if (a === b || ![a, b].every((key) => profiles[key] && people.some((p) => member(p) === key && free(p)))) return "Both coworkers need to be idle on this floor.";
		if (invitation && invitation.until > now) return "An invitation is already pending.";
		if (group?.guests.some((g) => g.key === a || g.key === b)) return "Already on a break. Try again shortly.";
		invitation = {
			keys: [a, b],
			until: now + 6e4
		};
		next = now;
		return "";
	}
	function sync(data) {
		if (!round && data?.recent?.length) {
			lastKind = data.recent[0].kind;
			for (const event of [...data.recent].reverse()) {
				for (const key of event.members) last.set(key, round);
				round++;
			}
		}
		profiles = data?.people ?? {};
		links = new Map((data?.links ?? []).map((l) => [edge(l.a, l.b), l]));
	}
	function end(now, complete = false, release = () => true) {
		if (!group) return;
		const { guests, kind } = group;
		if (complete) {
			pending = {
				members: guests.map((g) => g.key),
				kind
			};
			lastKind = kind;
			lastMoves.clear();
			guests.forEach(({ p, key }, i) => {
				const move = p.social?.moments?.find((m) => m.side === 1);
				if (!move) return;
				lastMoves.add(move.id);
				lastByPair.set(edge(key, guests[i + 1].key), move.id);
			});
		}
		for (const { p, spot } of guests) {
			delete p.social;
			if (release(p) && free(p) && p.spot === spot) {
				if (p.path.length) {
					if (!p.frames) returnToDesk(p);
				} else {
					p.action = {
						kind: "spot",
						spot: group.venue
					};
					settleDirection(p);
					p.wait = now + 2200 + spot % 4 * 650;
				}
			}
		}
		group = null;
		next = invitation ? now : now + (complete ? 24e3 + random() * 24e3 : 4600);
	}
	function step(people, spots, now, occupied, blocked) {
		if (group) {
			const { guests, kind, started, deadline } = group;
			if (guests.some(({ p, key, spot }) => !people.includes(p) || member(p) !== key || !free(p) || p.spot !== spot || blocked(p) || !profiles[key] || spots[spot]?.purpose !== group?.venue || (p.path.length ? started > 0 : p.x !== spots[spot].x || p.y !== spots[spot].y))) {
				end(now, false, (p) => people.includes(p) && !blocked(p));
				return;
			}
			if (!started) {
				if (now >= deadline) {
					end(now);
					return;
				}
				if (guests.some(({ p }) => p.path.length)) return;
				group.started = now;
				const plans = planMoments(guests, (a, b) => {
					const pair = edge(a, b);
					const link = links.get(pair);
					return link && {
						score: link.score,
						lastGesture: lastByPair.get(pair)
					};
				}, lastMoves, random);
				guests.forEach(({ p }, i) => {
					p.direction = i === 0 ? "east" : i === guests.length - 1 ? "west" : "south";
					p.social = {
						kind,
						index: i,
						size: guests.length,
						since: now,
						moments: plans[i]
					};
					p.action = {
						kind: "social",
						group: kind,
						title: activities[kind].label
					};
				});
			} else if (now - started >= 12e3) end(now, true);
			return;
		}
		if (invitation && (now >= invitation.until || invitation.keys.some((key) => !people.some((p) => member(p) === key && p.info.state === "idle")))) invitation = null;
		if (now < next || pending) return;
		next = now + 3600;
		const pool = people.filter((p) => (!invitation || invitation.keys.includes(member(p))) && profiles[member(p)] && free(p) && !blocked(p) && !p.path.length && !p.edge && !p.holding && spots[p.spot]?.kind !== "restroom");
		const unique = [...new Map(pool.map((p) => [member(p), p])).values()];
		if (unique.length < 2) return;
		const order = (p) => last.get(member(p)) ?? -1;
		unique.sort((a, b) => order(a) - order(b));
		const host = unique.find((p) => member(p) === invitation?.keys[0]) ?? unique[0], likes = profiles[member(host)].likes;
		const fresh = likes.filter((k) => k !== lastKind);
		const kind = fresh.length ? fresh[Math.floor(random() * fresh.length)] : likes[0];
		const size = unique.length > 2 && random() < .65 ? 3 : 2;
		const coffee = "coffee", lounge = "chat";
		for (const venue of kind === "coffee" ? [coffee, lounge] : [lounge, coffee]) {
			const seats = spots.map((s, i) => ({
				...s,
				i
			})).filter((s) => s.purpose === venue);
			let best = null;
			for (let i = 0; i < seats.length - 1; i++) {
				const row = seats.slice(i, i + size);
				const guests = [], keys = /* @__PURE__ */ new Set();
				for (const seat of row) {
					if (occupied.some((o) => intersects(o, seat) || o.frames && o.destination && intersects(o.destination, seat))) break;
					const occupants = people.filter((p) => p.spot === seat.i || intersects(p, seat) || p.frames && intersects(p.destination, seat));
					if (occupants.length > 1) break;
					const p = occupants[0];
					if (p && (!unique.includes(p) || p.spot !== seat.i || keys.has(member(p)))) break;
					if (p) keys.add(member(p));
					guests.push({
						p,
						spot: seat.i,
						key: ""
					});
				}
				if (guests.length < 2) continue;
				for (const guest of guests) {
					if (guest.p) continue;
					const rank = (p) => {
						let value = member(p) === member(host) ? 50 : 0;
						for (const key of keys) value += affinity(profiles[key], profiles[member(p)], kind, links.get(edge(key, member(p)))?.score);
						return value + (profiles[member(p)].likes.includes(kind) ? 2 : 0) - (order(p) === round - 1 && round > 0 ? 24 : 0);
					};
					guest.p = unique.filter((p) => !keys.has(member(p))).sort((a, b) => rank(b) - rank(a))[0];
					keys.add(member(guest.p));
				}
				if (!keys.has(member(host))) continue;
				const cost = guests.reduce((sum, { p, spot }) => sum + Math.hypot(p.x - spots[spot].x, p.y - spots[spot].y), 0);
				const weight = guests.length * 1e4 - cost;
				if (!best || weight > best.weight) best = {
					guests,
					weight
				};
			}
			if (!best) continue;
			const { guests } = best;
			invitation = null;
			group = {
				guests,
				kind,
				venue,
				deadline: now + 28e3,
				started: 0
			};
			for (const g of guests) {
				const { p, spot } = g;
				g.key = member(p);
				last.set(g.key, round);
				p.social = {
					kind,
					since: null
				};
				if (p.spot !== spot) {
					p.spot = spot;
					p.atDesk = false;
					p.action = {
						kind: "spot",
						spot: venue
					};
					startWalk(p, spots[spot]);
				}
			}
			round++;
			return;
		}
	}
	return {
		sync,
		step,
		invite,
		reset(now) {
			invitation = null;
			end(now, false, () => false);
		},
		get pending() {
			return pending;
		},
		take() {
			const e = pending;
			pending = null;
			return e;
		}
	};
}
// client/src/model/petBond.ts
var games = friendships_default.games;
var { warmup, rotation, maximum, pairGain } = friendships_default;
friendships_default.step / 3600;
({
	...friendships_default.cat,
	...friendships_default.dog
});
function nextGame(count, score = Math.min(maximum, count * pairGain)) {
	const game = score < maximum ? warmup[Math.floor(score / pairGain)] : rotation[Math.max(0, count - warmup.length) % rotation.length];
	if (!Object.hasOwn(games, game)) throw new Error("Unknown pair game");
	return game;
}
function createPetBond() {
	let count = 0, score = 0, shared = false, pending = null;
	return {
		get score() {
			return score;
		},
		get count() {
			return count;
		},
		get pending() {
			return pending;
		},
		sync(value, points) {
			shared = true;
			if (typeof value === "number" && Number.isInteger(value) && value >= 0) {
				count = value;
				score = points ?? Math.min(maximum, value * pairGain);
			}
		},
		finish(kind) {
			pending = kind;
			if (!shared) {
				count++;
				score = Math.min(maximum, score + pairGain);
			}
		},
		take() {
			const visit = pending;
			pending = null;
			return visit;
		}
	};
}
var roles_default = {
	teams: [
		[
			"dev",
			"Developer",
			"DEVELOPERS",
			"#88cff4",
			"#445b81"
		],
		[
			"design",
			"Designer",
			"DESIGNERS",
			"#f4ba71",
			"#955350"
		],
		[
			"analyst",
			"Analyst",
			"ANALYSTS",
			"#a3dfa1",
			"#356865"
		],
		[
			"manager",
			"Manager",
			"MANAGERS",
			"#cea1f5",
			"#655183"
		],
		[
			"flex",
			"Unclassified",
			"UNASSIGNED",
			"#b8c0bb",
			"#555771"
		],
		[
			"art",
			"Artist",
			"ARTISTS",
			"#ffa696",
			"#85465b"
		],
		[
			"animation",
			"Animator",
			"ANIMATORS",
			"#fabbda",
			"#794d75"
		],
		[
			"audio",
			"Audio designer",
			"AUDIO",
			"#f6ce77",
			"#77603b"
		],
		[
			"qa",
			"QA engineer",
			"QUALITY ASSURANCE",
			"#b4e696",
			"#426352"
		],
		[
			"ops",
			"DevOps engineer",
			"OPERATIONS",
			"#72ded8",
			"#345c69"
		],
		[
			"writer",
			"Writer",
			"WRITERS",
			"#ffb884",
			"#824f47"
		],
		[
			"research",
			"Researcher",
			"RESEARCH",
			"#92cffe",
			"#394e79"
		],
		[
			"security",
			"Security engineer",
			"SECURITY",
			"#e6add7",
			"#564265"
		],
		[
			"game",
			"Game designer",
			"GAME DESIGN",
			"#d4c592",
			"#716143"
		],
		[
			"tools",
			"Tools engineer",
			"TOOLS",
			"#b4baff",
			"#485382"
		]
	],
	seatBlock: 1e3
};
// plugins/incubator/src/roles.js
var TEAMS = roles_default.teams.map(([id, label, name, color, rug]) => ({
	id,
	label,
	name,
	color,
	rug
}));
var SEAT_BLOCK = roles_default.seatBlock;
var teams = new Map(TEAMS.map((t, i) => [t.id, i]));
var fallback = TEAMS.findIndex((team) => team.id === "flex");
function teamIndex(role) {
	return teams.get(role) ?? fallback;
}
var rules = [
	[
		"dev",
		8,
		/\b(?:c\+\+|c#)(?!\w)/
	],
	[
		"manager",
		10,
		/\b(?:orchestrat\w*|coordinat(?:e|or|ing)|project manager|producer|team lead|manage (?:the |all )?(?:sessions|agents|team)|approve and relay|sprint planning|task delegation|project planning)\b/
	],
	[
		"qa",
		9,
		/\b(?:qa|tester|regression|smoke tests?|test plans?|test cases?|unit tests?|integration tests?|end to end tests?|playwright|playtest\w*|bug repro\w*|fix verification|quality assurance)\b/
	],
	[
		"security",
		9,
		/\b(?:security|threat model\w*|vulnerabilit\w*|penetration test\w*|permissions audit|access control|hardening)\b/
	],
	[
		"ops",
		8,
		/\b(?:devops|ci(?: cd)?|cd pipeline|continuous integration|deploy\w*|docker\w*|kubernetes|nginx|infrastructure|terraform|hosting|linux admin\w*|release engineering|github actions|build farm|backups?)\b/
	],
	[
		"audio",
		8,
		/\b(?:audio|sounds?|sfx|foley|soundtrack|music|composer|voice ?over|dubbing|ambience|ambient sounds?)\b/
	],
	[
		"animation",
		8,
		/\b(?:animat\w*|rigg?ing|rigs?|walk cycles?|motion capture|mocap|keyframes?|retargeting|skeletal motion|idle poses?)\b/
	],
	[
		"tools",
		8,
		/\b(?:tools engineer|editor (?:extension|plugin|tools?)|tooling|asset pipeline|importer|exporter|automation scripts?|commandlets?|build tools?|cli tools?|blender add ?ons?|mcp server)\b/
	],
	[
		"writer",
		8,
		/\b(?:writers?|copywriting|write ?ups?|rewrite|proofread\w*|documentation|docs|readme|dialogue|narrative|storyline|lore|worldbuilding|translations?|locali[sz]\w*|changelog|release notes|tutorials?|screenplay|backstory)\b/
	],
	[
		"game",
		7,
		/\b(?:game design\w*|level design|gameplay|game mechanics|skill trees?|progression|combat balance|economy|loot tables?|player menus?|sky dial|day night cycle|encounters?|quests?|abilities|spell system|combat system|game systems?|level layout|crafting|inventory system)\b/
	],
	[
		"research",
		8,
		/\b(?:research\w*|literature review|feasibility|survey|find references|explore options|case study|best practices)\b/
	],
	[
		"art",
		7,
		/\b(?:artists?|artwork|concepts? art|pixel art|character (?:art|portraits?)|look ?sheet|art direction|moodboards?|draw(?:ing)?|illustrat\w*|paint(?:er|ing|ed)?|sprites?|tilesets?|sculpt\w*|modell?ing|3d art|hand painted|vfx|visual effects|world remaster|environment art)\b/
	],
	[
		"art",
		5,
		/\b(?:hair\d*|face\d*|mesh(?:es)?|cloth|capes?|outfits?|ground effects?|emblems?|textures?|materials?|scalp|character heads?|wood|foliage|palette|shading|lighting|portraits?)\b/
	],
	[
		"design",
		6,
		/\b(?:ui|ux|user interface|user experience|accessibility|wireframes?|mock ?ups?|layouts?|typography|branding|icons?|dashboard|menus?|visuals?|redesign|design system)\b/
	],
	[
		"qa",
		5,
		/\b(?:test(?:ing|s)?|validation|validat\w*|verify|verification|reproduce)\b/
	],
	[
		"analyst",
		6,
		/\b(?:analy[sz]\w*|analytics|benchmark\w*|telemetry|metrics|balance plan|gap check|report|performance analysis|data extraction|profiling|spreadsheets?)\b/
	],
	[
		"analyst",
		8,
		/^(?:review|audit|compare|check|inspect|investigate|diagnose|evaluate)\b/
	],
	[
		"analyst",
		3,
		/\b(?:review|audit|investigation|check|proof|balance|extraction|compare)\b/
	],
	[
		"dev",
		8,
		/\b(?:programming|programmer|developer|refactor\w*|debug\w*|codebase|source code|runtime|compile\w*|crash\w*|pathfinding|algorithms?|typescript|python|sql|react|database|backend|frontend|apis?|shader code|bug fix|memory leak)\b/
	],
	[
		"dev",
		4,
		/\b(?:build(?:ing)?|implement\w*|develop\w*|integrat\w*|fix(?:ing)?|code|coding|software|pipeline|ship|shard controlled|simulator|server|client|scripting|optim[izs]\w*|rebuild|migration|porting|patch|feature|unreal engine)\b/
	],
	[
		"design",
		3,
		/\b(?:design\w*|polish|restyle|look and feel)\b/
	],
	[
		"writer",
		3,
		/^(?:write|draft|summari[sz]e|document|translate)\b/
	]
];
function inferRole(task) {
	const text = String(task ?? "").normalize("NFKC").toLowerCase().replace(/[_/\\:–—-]+/g, " ").replace(/\s+/g, " ").trim();
	const scores = /* @__PURE__ */ new Map();
	for (const [id, weight, re] of rules) {
		const match = text.match(re);
		if (!match) continue;
		const entry = scores.get(id) ?? {
			role: id,
			score: 0,
			reason: match[0]
		};
		entry.score += weight;
		scores.set(id, entry);
	}
	return [...scores.values()].sort((a, b) => b.score - a.score)[0] ?? {
		role: "flex",
		score: 0,
		reason: ""
	};
}
function classifyRole(a) {
	return teams.has(a.role) ? a.role : inferRole(a.task).role;
}
// client/src/model/roles.ts
function acquireRole(a, prior) {
	if (a.scheduled !== void 0) return a;
	const match = inferRole(a.task);
	const retained = match.role === "flex" && prior?.id === a.id && prior?.provider === a.provider && projectKey(prior) === projectKey(a) && prior?.role && prior.role !== "flex";
	return {
		...a,
		role: retained ? prior.role : match.role,
		roleReason: retained ? "Earlier task in this session" : match.reason ? "Matched “" + match.reason + "”" : "No specific task signal"
	};
}
function hasDesk(a) {
	if (a.scheduled !== void 0) return a.scheduled;
	return a.state !== "recent" || !!a.handoff;
}
function floorPeople(agents, employees, mode = "persistent") {
	if (!employees?.length) return agents;
	if (mode === "flex") return agents.filter((a) => !a.id.startsWith("employee:")).map(({ desk, scheduled, ...session }) => session.state === "unknown" ? {
		...session,
		scheduled: false
	} : session);
	const occupied = new Set(agents.filter((a) => a.scheduled).map((a) => a.employee));
	const idle = employees.filter((p) => !p.reserve && !occupied.has(p.key)).map((p) => ({
		id: "employee:" + p.key,
		provider: "Studio",
		employee: p.key,
		desk: p.number,
		developer: p.name,
		role: p.role,
		look: p.look,
		project: "Studio",
		task: "Between assignments",
		health: {},
		state: "idle",
		scheduled: true
	}));
	return [...agents, ...idle];
}
function friendshipKey(a) {
	return a.employee ? "Studio|" + a.employee : a.provider + "|" + a.id;
}
function projectName(a) {
	return String(typeof a === "string" ? a : a?.project ?? "").trim() || "Unassigned";
}
function projectKey(a) {
	return projectName(a).toLowerCase().replace(/[\s_-]+/g, "-");
}
// client/src/model/legacyBonds.ts
var storageKey = "incubator-office-cat-v1";
function legacyRows(raw) {
	try {
		const rows = JSON.parse(raw || "[]");
		if (Array.isArray(rows)) return rows.slice(-80).filter((row) => Array.isArray(row) && row.length === 2 && typeof row[0] === "string" && /^(Claude|Codex)\|[\w-]{1,128}$/.test(row[0]) && Number.isInteger(row[1]) && row[1] > 0 && row[1] <= friendships_default.maximum);
	} catch {}
	return [];
}
// client/src/sim/bonds.ts
var key = (p) => friendshipKey({
	...p.info,
	id: p.id
});
function friendships(actors, pet = "cat") {
	const bonds = /* @__PURE__ */ new Map();
	let order = null, persistent = false, shared = false, interaction = null;
	function sync(scores) {
		persistent = false;
		shared = true;
		if (!scores) return;
		order = null;
		bonds.clear();
		for (const [agent, score] of scores) bonds.set(agent, score);
	}
	function load() {
		order = null;
		if (pet !== "cat") return;
		persistent = true;
		try {
			for (const [agent, amount] of legacyRows(localStorage.getItem(storageKey))) bonds.set(agent, amount);
		} catch {}
	}
	const score = (p) => bonds.get(key(p)) ?? 0;
	function record(p, kind) {
		interaction = [key(p), kind];
		const amount = friendships_default[pet][kind];
		if (shared || !amount) return;
		order = null;
		const next = Math.min(friendships_default.maximum, score(p) + amount);
		bonds.delete(key(p));
		bonds.set(key(p), next);
		if (bonds.size > 80) bonds.delete(bonds.keys().next().value);
		if (persistent) try {
			localStorage.setItem(storageKey, JSON.stringify([...bonds]));
		} catch {}
	}
	function favorites() {
		if (!order) order = new Map([...bonds.keys()].map((k, i) => [k, i]));
		return [...actors.values()].filter((p) => score(p) && ["idle", "busy"].includes(p.info.state)).sort((a, b) => score(b) - score(a) || (order?.get(key(b)) ?? 0) - (order?.get(key(a)) ?? 0)).slice(0, 3);
	}
	return {
		load,
		sync,
		record,
		favorites,
		score,
		scores: () => [...bonds],
		get pending() {
			return interaction;
		},
		take() {
			const event = interaction;
			interaction = null;
			return event;
		}
	};
}
// client/src/sim/catCare.ts
var bowl = {
	x: 1062,
	y: 154
};
var perch = (p) => ({
	x: p.x + 42,
	y: p.y - 3
});
var servingSpot = {
	x: 1006,
	y: 146
};
function createCatCare(cat, actors, assignments, slot, startWalk, returnToDesk, kitchen = () => ({
	x: 0,
	y: 0
}), staff = () => /* @__PURE__ */ new Map()) {
	let request = null, lastHelper = null, nextSocial = 7e4, nextKind = "lap", intention = null;
	const friends = friendships(actors);
	const firstName = (p) => p.info.developer.split(" ")[0];
	function available(p) {
		if (!p) return false;
		if (!isAvailable(p, "care")) return false;
		for (const [id, j] of assignments.jobs) if ((id === p.id || j.host === p.id) && j.phase !== "working") return false;
		return ![...actors.values()].some((other) => other.visit?.host === p.id);
	}
	function choices() {
		return [...actors.values()].filter(available).sort((a, b) => Number(a.id === lastHelper) - Number(b.id === lastHelper) || Number(a.info.state === "busy") - Number(b.info.state === "busy") || b.x - a.x);
	}
	function deskVisit(now) {
		const familiar = !request && now >= nextSocial ? friends.favorites().filter(available) : [];
		const busy = (p) => p.info.state === "busy";
		const chosen = nextKind === "attention" && familiar.length ? familiar.find(busy) ?? choices().find(busy) : null;
		const p = chosen ?? familiar[0] ?? choices()[0];
		if (!p) return null;
		const kind = chosen ? "attention" : familiar.length ? "lap" : "pet";
		return {
			...perch(p),
			desk: slot(p.slot),
			visitor: p.id,
			mode: kind === "lap" || kind === "attention" ? "approach" : "visit",
			kind,
			activity: kind === "lap" ? "Looking for a nap with " + firstName(p) : kind === "attention" ? "Sneaking up on " + firstName(p) : "Visiting " + firstName(p) + " for pets"
		};
	}
	function begin(p, kind, now) {
		lastHelper = p.id;
		if (kind === "pet" && request === "pet" || kind === "fetch" && request === "feed") request = null;
		cat.care = {
			kind,
			who: p.id,
			at: now
		};
		cat.next = 1e400;
		p.care = kind;
		if (p.slot !== -1) p.action = {
			kind: "care",
			pet: "cat",
			task: kind
		};
		cat.mode = "care";
		if (kind === "lap" || kind === "attention") {
			nextSocial = now + (kind === "lap" ? 52e3 : 72e3);
			nextKind = kind === "lap" ? "attention" : "lap";
			cat.activity = kind === "lap" ? "Curled up on " + firstName(p) + "’s lap" : "Tapping " + firstName(p) + " for attention";
		} else if (kind === "pet") cat.activity = "Being petted by " + firstName(p);
		else cat.activity = "Waiting for " + firstName(p) + " at the food bowl";
	}
	function serve(plan, people, now) {
		const serveAt = {
			x: servingSpot.x + kitchen().x,
			y: servingSpot.y + kitchen().y
		};
		for (const p of choices()) {
			if (request !== "feed" && p.info.state !== "idle") continue;
			const frames = planTrip(plan, p, serveAt, [...people.filter((other) => other !== p), cat], 96);
			if (!frames?.length) continue;
			p.atDesk = false;
			p.spot = -1;
			startWalk(p, serveAt);
			p.frames = frames;
			p.holding = false;
			begin(p, "fetch", now);
			return true;
		}
		return false;
	}
	function arrive(visitor, plan, people, now) {
		if (visitor) {
			const colleague = staff().get(visitor);
			if (colleague && isAvailable(colleague, "greeting") && Math.abs(cat.x - colleague.x) === 42 && cat.y === colleague.y - 3) {
				cat.direction = cat.x < colleague.x ? "east" : "west";
				begin(colleague, "pet", now);
				return;
			}
			const p = actors.get(visitor);
			cat.direction = "west";
			if (available(p) && perch(p).x === cat.x && perch(p).y === cat.y) begin(p, request === "pet" || intention === "attention" && p.info.state !== "busy" ? "pet" : intention ?? "pet", now);
			else {
				cat.mode = "idle";
				cat.activity = cat.desk ? "Watching the office from a desk" : "Watching the bustle";
			}
		} else if (cat.x === bowl.x + kitchen().x && cat.y === bowl.y + kitchen().y) {
			cat.direction = "west";
			if (!serve(plan, people, now)) {
				cat.mode = request === "feed" ? "wait" : "eat";
				cat.activity = request === "feed" ? "Waiting by the food bowl" : "Eating from the food bowl";
			}
		}
		intention = null;
		if (request && !cat.care) cat.next = now + 500;
	}
	function end(now, interrupted = false) {
		const care = cat.care;
		if (!care) return;
		const p = actors.get(care.who) ?? staff().get(care.who);
		cat.care = null;
		const desk = care.kind !== "fetch" && care.kind !== "pour";
		cat.mode = desk ? "idle" : care.kind === "fetch" ? "wait" : "eat";
		cat.activity = desk ? cat.desk ? "Purring on the desk" : "Purring after a scratch" : care.kind === "fetch" ? "Waiting by the food bowl" : "Eating from the food bowl";
		cat.next = now + (request ? 500 : desk ? 1700 : 4800);
		if (p?.care !== care.kind) return;
		p.care = null;
		if (p.slot === -1) return;
		if (desk && cat.desk) {
			cat.x = cat.desk.px + 42;
			cat.y = cat.desk.py - 3;
		}
		if (interrupted) return;
		if (care.kind !== "fetch") friends.record(p, care.kind);
		if (desk) {
			nextSocial = Math.max(nextSocial, now + 31e3);
			p.action = { kind: "desk" };
			p.wait = now + 4e3;
		} else returnToDesk(p);
	}
	function tick(now) {
		const care = cat.care;
		if (!care) return;
		const p = actors.get(care.who) ?? staff().get(care.who);
		if (!p || !p.care || p.ownerWait || p.visit || !["idle", "busy"].includes(p.info.state)) {
			end(now, true);
			return;
		}
		const age = now - care.at;
		if (care.kind === "lap") {
			const u = Math.min(1, age / 760, (14e3 - age) / 760);
			const settle = Math.max(0, u * u * (3 - 2 * u));
			cat.x = p.x + 42 - Math.round(31 * settle);
			cat.y = p.y - 3 + Math.round(6 * settle - 10 * Math.sin(Math.PI * settle));
			if (age >= 14e3) end(now);
		} else if (care.kind === "attention") {
			if (age >= 2250) {
				friends.record(p, "attention");
				begin(p, "pet", now);
			}
		} else if (care.kind === "fetch") {
			if (age > 36e3) end(now);
			else if (!p.path.length) {
				p.direction = "east";
				p.care = "pour";
				p.action = {
					kind: "care",
					pet: "cat",
					task: p.care
				};
				cat.care = {
					kind: "pour",
					who: p.id,
					at: now
				};
				cat.activity = firstName(p) + " is filling the food bowl";
			}
		} else {
			if (care.kind === "pour" && age > 1950) {
				cat.mode = "eat";
				cat.activity = "Eating with " + firstName(p);
			}
			if (age > (care.kind === "pour" ? 3700 : 4300)) end(now);
		}
	}
	function queue(kind, now) {
		if (!["pet", "feed"].includes(kind)) return;
		if (cat.care && kind === (["fetch", "pour"].includes(cat.care.kind) ? "feed" : "pet") && cat.care.kind !== "lap") return;
		request = kind;
		if (!cat.path.length && !cat.care) cat.next = now;
	}
	return {
		friends,
		socialDue: (now) => now >= nextSocial,
		intend(kind) {
			intention = kind;
		},
		queue,
		cancel(now) {
			request = intention = null;
			const helper = cat.care && actors.get(cat.care.who);
			end(now, true);
			if (helper && !helper.visit && !helper.ownerWait && ["idle", "busy"].includes(helper.info.state)) {
				if (helper.atDesk) helper.action = { kind: "desk" };
				else returnToDesk(helper);
			}
		},
		get request() {
			return request;
		},
		deskVisit,
		arrive,
		tick,
		end
	};
}
// client/src/sim/catFriends.ts
function trail(plan, cat, leader, people, launch) {
	const { frames, index } = leader;
	if (!frames || leader.ownerWait || leader.door || leader.care || leader.holding) return;
	const distance = Math.hypot(leader.x - cat.x, leader.y - cat.y);
	if (distance > 250 || distance < 54 && !launch) return;
	const ahead = Math.min(32, Math.max(0, Math.floor((distance - 64) / 4)));
	for (let i = Math.min(frames.length - 1, index + ahead); i >= index; i -= 8) {
		const point = frames[i];
		if (!point.direction || intersects(point, leader.destination) || plan.blocked(point.x, point.y)) continue;
		const to = {
			x: point.x,
			y: point.y
		};
		const walk = planTrip(plan, cat, to, people, 108, { launch: launch ?? void 0 });
		if (walk?.length && !walk.some((f, step) => f.jump && intersects(f, frames[index + step] ?? leader.destination)) && walk.length < 108 && walk.length > i - index + 10 && !walk.some((f) => !f.jump && people.some((p) => !p.frames && intersects(p, f)))) return {
			to,
			walk
		};
	}
}
// client/src/sim/catMotion.ts
function createCatMotion({ random = Math.random, cat, care, actors, staff = () => /* @__PURE__ */ new Map(), slot, nap, kitchen }) {
	let clock, plan, persistent, spots, studioVisitActor = null, studioNextVisit = 22e3;
	let following = null, nextTrail = 0, trailUntil = 0;
	function catLaunch(d, p) {
		return d ? {
			x: p.x,
			y: d.y + 93
		} : p.x === nap().x && p.y === nap().y ? {
			x: p.x,
			y: persistent ? 299 : 260
		} : p;
	}
	function sendCat(to, walk, desk = null) {
		cat.desk = desk;
		cat.path = [to];
		cat.frames = walk;
		cat.index = 0;
		cat.destination = to;
		cat.perched = !!desk || !!walk.at(-1)?.jump;
		cat.next = clock + 9e3;
	}
	function followFriend(people) {
		nextTrail = clock + 520;
		const from = catLaunch(cat.desk, cat);
		const launch = from === cat ? null : {
			...from,
			jump: Math.abs(from.y - cat.y)
		};
		const candidates = following ? [actors.get(following)] : care.friends.favorites();
		for (const p of candidates) {
			if (!p || !p.frames || spots[p.spot]?.kind === "restroom" || following && clock >= trailUntil) continue;
			const path = trail(plan, cat, p, people, launch);
			if (!path) continue;
			if (!following) trailUntil = clock + 12e3;
			following = p.id;
			studioVisitActor = null;
			cat.mode = "follow";
			cat.activity = "Following " + p.info.developer.split(" ")[0];
			sendCat(path.to, path.walk);
			return;
		}
		if (following) {
			const leader = actors.get(following);
			if (leader) care.friends.record(leader, "follow");
			following = null;
			nextTrail = clock + 26e3;
			cat.mode = "idle";
			cat.activity = "Watching the bustle";
			cat.next = clock + 1450;
		}
	}
	let nextStaffVisit = 0;
	const lastPetting = /* @__PURE__ */ new Map();
	function visitStaff(people, dogFriend) {
		if (care.request === "feed" || !care.request && clock < nextStaffVisit) return false;
		const availableStaff = staff();
		if (!availableStaff.size) return false;
		nextStaffVisit = clock + 1500;
		for (const p of availableStaff.values()) {
			if (p.id === dogFriend || !isAvailable(p, "greeting")) continue;
			if (!care.request && clock - (lastPetting.get(p.id) ?? -1e400) < 105e3) continue;
			const from = catLaunch(cat.desk, cat);
			for (const side of [1, -1]) {
				const to = {
					x: p.x + side * 42,
					y: p.y - 3
				};
				if (plan.blocked(to.x, to.y)) continue;
				const walk = planTrip(plan, cat, to, people, 96, { launch: from === cat ? null : {
					...from,
					jump: Math.abs(from.y - cat.y)
				} });
				if (!walk?.length) continue;
				studioVisitActor = p.id;
				lastPetting.set(p.id, clock);
				nextStaffVisit = clock + 38e3;
				cat.mode = "visit";
				cat.activity = "Going to see " + p.info.developer;
				sendCat(to, walk);
				return true;
			}
		}
		return false;
	}
	function catDestination(people) {
		following = null;
		let choices = [
			{
				...nap(),
				mode: "nap",
				activity: "Napping on the sofa"
			},
			{
				x: bowl.x + kitchen().x,
				y: bowl.y + kitchen().y,
				activity: "Heading to the food bowl"
			},
			...persistent ? [
				{
					x: 1492,
					y: 403,
					mode: "nap",
					activity: "Napping on the rug"
				},
				{
					x: 602,
					y: 154,
					activity: "Patrolling the hallway"
				},
				{
					x: 1800,
					y: 445,
					activity: "Watching the skyline"
				}
			] : [
				{
					x: 758,
					y: 353,
					mode: "nap",
					activity: "Napping on the rug"
				},
				{
					x: 622,
					y: 77,
					activity: "Patrolling the hallway"
				},
				{
					x: 1269,
					y: 371,
					activity: "Watching the parking lot"
				}
			]
		];
		for (let actor of actors.values()) if (actor.info.state !== "recent" && actor.info.state !== "unknown") {
			let d = slot(actor.slot);
			choices.push({
				x: d.x + 86,
				y: d.y + 12,
				activity: "Climbing " + actor.info.developer.split(" ")[0] + "'s desk",
				desk: d
			});
		}
		const requestedDesk = care.request === "pet" && care.deskVisit(clock);
		if (care.request === "pet" && !requestedDesk) {
			cat.next = clock + 2e3;
			return;
		}
		let cycle = cat.cycle++ % 5, t = requestedDesk || (care.request === "feed" ? choices[1] : (cycle === 1 || clock >= studioNextVisit || care.socialDue(clock)) && care.deskVisit(clock)) || (cycle === 0 ? choices[1] : cycle === 1 ? choices.length > 5 ? choices[5 + Math.floor(random() * (choices.length - 5))] : choices[3] : cycle === 2 ? choices[3] : cycle === 3 ? choices[random() < .5 ? 0 : 2] : choices[4]);
		const from = catLaunch(cat.desk, cat), to = catLaunch(t.desk, t);
		const walk = planTrip(plan, cat, to, people, 82, {
			launch: from !== cat ? {
				...from,
				jump: Math.abs(from.y - cat.y)
			} : null,
			landing: to !== t ? {
				x: t.x,
				y: t.y,
				jump: Math.abs(to.y - t.y)
			} : null
		});
		if (!walk?.length) {
			if (walk && t === choices[1]) {
				cat.next = clock + 5e3;
				care.arrive(null, plan, people, clock);
				return;
			}
			cat.next = clock + 2e3;
			return;
		}
		studioVisitActor = t.visitor ?? null;
		care.intend(t.kind);
		if (studioVisitActor) studioNextVisit = clock + 6e4 + random() * 4e4;
		cat.mode = t.mode ?? "idle";
		cat.activity = t.activity;
		sendCat(to, walk, t.desk);
	}
	let retryGame = 0;
	function joinGame(to, people) {
		if (!to || !to.requested && (cat.desk || care.socialDue(clock) && care.deskVisit(clock)) || clock < retryGame || clock > to.until - 1800 || !to.requested && clock < cat.next - 4e3 || care.request || cat.mode === "eat" && clock < cat.next || following || plan.blocked(to.x, to.y)) return false;
		retryGame = clock + 900;
		const from = catLaunch(cat.desk, cat);
		const walk = planTrip(plan, cat, to, people, 96, { launch: from === cat ? null : {
			...from,
			jump: Math.abs(from.y - cat.y)
		} });
		if (!walk?.length || clock + walk.length * 40 >= to.until - 200) return false;
		studioVisitActor = null;
		cat.mode = "join";
		cat.activity = "Joining the dog";
		sendCat(to, walk);
		return true;
	}
	function moveCat() {
		if (!cat.frames) return;
		if (followRoute(cat, "cat")) {
			cat.frames = null;
			cat.path = [];
			if (following) {
				nextTrail = cat.next = clock + 40;
				return false;
			}
			cat.next = clock + studioCatArrival();
			return true;
		}
	}
	function studioCatArrival() {
		if (studioVisitActor && cat.mode === "visit" && cat.desk) return 2500 + random() * 1800;
		return 6500 + random() * 12e3;
	}
	return {
		get visitor() {
			return studioVisitActor;
		},
		get following() {
			return following;
		},
		forget(id) {
			if (following === id) following = null;
		},
		reset(time) {
			care.end(time, true);
			studioVisitActor = following = null;
			Object.assign(cat, nap(), {
				playing: false,
				desk: null,
				path: [],
				frames: null,
				mode: "nap",
				activity: "Napping on the sofa",
				next: time + 3e3
			});
		},
		prepare(now, room, people, invitation, dogFriend = null) {
			clock = now;
			({plan, persistent, spots} = room);
			care.tick(clock);
			if (cat.path.length || cat.care) return;
			if (cat.playing && !care.request && clock < cat.next) return;
			if (!care.request && clock >= nextTrail && clock >= cat.next - 4e3) followFriend(people);
			if (cat.path.length) return;
			if (joinGame(invitation, people)) return;
			if ((clock >= cat.next || !cat.desk && cat.mode === "idle" && clock >= cat.next - 6500) && !following && visitStaff(people, dogFriend)) return;
			if (clock >= cat.next) catDestination(people);
		},
		advance: moveCat
	};
}
// client/src/sim/frameBuffer.ts
function createFrameBuffer(background, nowMs = Date.now) {
	const film = [];
	let sink = null, flushCapture = null, cast = null, poseCount = 0;
	function record({ agents, care, actors, janitor, clock, companion, breaks, zones, seatSignature, cat, visitor }, force = false, display = false) {
		const at = nowMs() / 1e3;
		if (!display && (!agents.length && !companion?.bond.pending || !force && !breaks?.pending && !care.friends.pending && !companion?.friends.pending && !companion?.bond.pending && at - (film.at(-1)?.at ?? 0) < .12)) return;
		if (!cast) cast = agents.map(({ id, developer, employee, deskStyle, scheduled, intern, mentorId, handoff, look, role, state, provider, project, event, health }) => ({
			id,
			developer,
			employee,
			deskStyle,
			scheduled,
			intern,
			mentorId,
			handoff,
			look,
			role,
			state,
			provider,
			project,
			event,
			health: {
				signal: health?.signal,
				compactions: health?.compactions,
				index_available: health?.index_available,
				index_complete: health?.index_complete,
				refresh_suggested: health?.refresh_suggested
			}
		}));
		const poses = /* @__PURE__ */ new Map();
		for (const a of actors.values()) {
			const { x, y, direction, distance, spot, atDesk, action, holding, chatSide, ownerWait, meetingStanding, seatedAt, leaving, door } = a;
			poses.set(a.id, {
				look: a.slot === -1 ? a.info.look : void 0,
				x,
				y,
				direction,
				distance,
				spot,
				atDesk,
				action,
				activity: describe(action),
				holding,
				chatSide,
				ownerWait,
				meetingStanding,
				seatedAt,
				leaving,
				door: !!door,
				visit: a.visit && {
					host: a.visit.host,
					delegate: a.visit.delegate,
					assignment: a.visit.assignment,
					arrived: a.visit.arrived
				},
				care: a.care,
				social: a.social,
				path: a.path.length ? [1] : []
			});
		}
		const shot = {
			version: 2,
			gathering: display ? void 0 : breaks?.take() ?? void 0,
			interaction: display ? void 0 : care.friends.take() ?? void 0,
			petVisit: display ? void 0 : companion?.bond.take() ?? void 0,
			dogInteraction: display ? void 0 : companion?.friends.take() ?? void 0,
			staff: true,
			janitor: janitor.frame(clock),
			dog: companion?.pose() ?? null,
			at,
			clock,
			cast,
			poses,
			zones,
			signature: seatSignature,
			kitten: cat ? {
				x: cat.x,
				y: cat.y,
				distance: cat.distance,
				direction: cat.direction,
				activity: cat.activity,
				mode: cat.mode,
				care: cat.care,
				desk: !!cat.desk,
				path: cat.path.slice(0, 1)
			} : null,
			visitor
		};
		if (display) return {
			...shot,
			cast: agents,
			janitorActivity: janitor.activity
		};
		sink?.(shot);
		if (background) return;
		film.push(shot);
		poseCount += poses.size;
		while (film.length > 1 && (at - film[0].at > 600 || film.length > 5e3 || poseCount > 75e3)) poseCount -= film.shift().poses.size;
	}
	return {
		record,
		invalidate() {
			cast = null;
		},
		capture(callback, flush = null) {
			sink = callback;
			flushCapture = flush;
		},
		flush() {
			flushCapture?.();
		},
		recent() {
			return film.filter((f) => f.at >= nowMs() / 1e3 - 600);
		}
	};
}
// client/src/sim/visits.ts
function createVisits({ actors, assignments, returnToDesk, needsOwner, startWalk, obstacles }) {
	const visited = /* @__PURE__ */ new Set();
	let nextVisitCheck = 0;
	function step(people, { clock, links, plan }, replay = null) {
		const involved = /* @__PURE__ */ new Set();
		for (const actor of people) actor.chatSide = null;
		for (const actor of people) {
			const v = actor.visit;
			if (!v) continue;
			const host = actors.get(v.host);
			if (!host || host.ownerWait || host.info.state === "unknown" || !host.atDesk || host.path.length || clock >= v.until) {
				if (v.assignment && host && !actor.path.length && clock >= v.until) assignments.delivered(actor.id, v);
				returnToDesk(actor);
				continue;
			}
			involved.add(actor);
			involved.add(host);
			if (!actor.path.length) host.chatSide = actor.x < host.x ? "west" : "east";
		}
		if (!replay && clock < nextVisitCheck) return involved;
		nextVisitCheck = clock + 600;
		const byKey = new Map(people.map((p) => [p.info.provider + "|" + p.id, p]));
		const available = (p) => !!p && isAvailable(p, "visit") && !involved.has(p) && !needsOwner(p.info);
		const attempted = /* @__PURE__ */ new Set();
		for (const link of replay ? [replay] : [...assignments.requests(actors), ...links]) {
			if (!link.visit && !replay || !link.to || link.kind === "wait" || !replay && !("assignment" in link && link.assignment) && "id" in link && visited.has(link.id)) continue;
			const actor = byKey.get(link.from), host = byKey.get(link.to);
			if (!replay && link.kind === "delegate" && actor && host?.info.mentorId === actor.id) continue;
			if (!("assignment" in link && link.assignment) && (actor?.info.handoff || host?.info.handoff)) continue;
			if ("assignment" in link && link.assignment && host?.info.state === "idle" && !host.atDesk && !host.ownerWait && !host.path.length) returnToDesk(host);
			if (!available(actor) || !available(host) || actor === host || attempted.has(actor) || actor.info.state !== "busy" && link.kind !== "report" || host.info.state === "waiting") continue;
			attempted.add(actor);
			const side = actor.x < host.x ? -1 : 1;
			const others = people.filter((p) => p !== actor);
			others.push(...obstacles());
			for (const dx of [side * 56, -side * 56]) {
				const end = {
					x: host.x + dx,
					y: host.y + 22
				};
				if (plan.blocked(end.x, end.y) || others.some((p) => intersects(end, p.destination && p.frames ? p.destination : p))) continue;
				const frames = planTrip(plan, actor, end, others, 86 + actor.info.look % 21);
				if (!frames?.length) continue;
				actor.spot = -1;
				actor.atDesk = false;
				actor.visit = {
					host: host.id,
					delegate: link.kind === "delegate" || !!("assignment" in link && link.assignment),
					assignment: "assignment" in link && link.assignment ? link.kind : void 0,
					until: clock + frames.length * 40 + 12e3
				};
				actor.action = {
					kind: "visit",
					host: host.id,
					name: host.info.developer,
					assignment: actor.visit.assignment,
					delegate: actor.visit.delegate,
					replay: !!replay
				};
				startWalk(actor, end);
				actor.frames = frames;
				actor.holding = false;
				involved.add(actor);
				involved.add(host);
				if (!("assignment" in link && link.assignment)) "id" in link && visited.add(link.id);
				if (visited.size > 512) visited.delete(visited.values().next().value);
				break;
			}
		}
		return involved;
	}
	return {
		step,
		due: (time) => time >= nextVisitCheck
	};
}
// plugins/incubator/shared/studios.json
var studios_default = [
	{
		"id": "engineering",
		"name": "Engineering",
		"x": 36,
		"y": 145,
		"col": "#40587b",
		"trim": "#8edaff",
		"roles": [
			"dev",
			"dev",
			"dev",
			"dev",
			"ops",
			"security",
			"qa"
		]
	},
	{
		"id": "creative",
		"name": "Art & animation",
		"x": 640,
		"y": 145,
		"col": "#884a63",
		"trim": "#ffb79b",
		"roles": [
			"art",
			"art",
			"art",
			"art",
			"art",
			"animation",
			"animation"
		]
	},
	{
		"id": "sound",
		"name": "Design & sound",
		"x": 36,
		"y": 485,
		"col": "#895047",
		"trim": "#ffca7b",
		"roles": [
			"design",
			"design",
			"game",
			null,
			"writer",
			null,
			null,
			"audio"
		]
	},
	{
		"id": "production",
		"name": "Production & research",
		"x": 640,
		"y": 485,
		"col": "#584d7b",
		"trim": "#d6b3ff",
		"roles": [
			"manager",
			"manager",
			"manager",
			null,
			"analyst",
			"analyst",
			"research"
		]
	}
];
counters.map((p, i) => ({
	...p,
	x: 1236 + 211 * i
}));
var studioArchive = {
	x: 1041,
	y: 535,
	w: 103,
	h: 112,
	cols: 3
};
var kitchenOffset = {
	x: 548,
	y: 50
};
var studioNap = {
	x: 1440,
	y: 277
};
var studioStops = {
	home: {
		x: 1380,
		y: 859
	},
	door: {
		x: 1380,
		y: 915
	},
	sweep: {
		x: 425,
		y: 765,
		face: "east"
	},
	wipe: {
		x: 1308,
		y: 352,
		face: "east"
	},
	mug: {
		x: 1480,
		y: 168,
		face: "east"
	},
	plant: {
		x: 1690,
		y: 551,
		face: "east"
	},
	scan: {
		x: 1092,
		y: 732,
		face: "north"
	},
	images: {
		x: 1200,
		y: 777,
		face: "east"
	}
};
var station = (x, y, role = "flex", table = false) => ({
	x,
	y,
	px: x + 53,
	py: y + 52,
	role,
	table
});
var homes = /* @__PURE__ */ new Map();
for (const { x, y, roles } of studios_default) roles.forEach((role, i) => {
	if (!role) return;
	let id = teamIndex(role) * SEAT_BLOCK;
	while (homes.has(id)) id++;
	homes.set(id, station(x + 19 + i % 4 * 126, y + 47 + Math.floor(i / 4) * 124, role));
});
function studioRecording(people, slots) {
	const shared = {};
	const signature = {};
	for (const a of people) {
		const seat = slots.get(a.id);
		const key = a.desk ? teamIndex(a.role) * SEAT_BLOCK + (a.desk ?? 0) - 1 : TEAMS.length * SEAT_BLOCK + seat - sharedBase;
		signature[a.id] = key;
		if (key !== seat) shared[key] = seat;
	}
	return {
		signature,
		shared
	};
}
var sharedBase = teamIndex("flex") * SEAT_BLOCK;
function studioSlot(id) {
	if (homes.has(id)) return homes.get(id);
	const i = id - sharedBase;
	if (i < 4) return station(659 + 126 * i, 902);
	if (i < 8) return station(65 + 122 * (i - 4), 929, "flex", true);
	const j = i - 8;
	return station(55 + j % 4 * 126 + (j % 8 >= 4 ? 604 : 0), 1140 + Math.floor(j / 8) * 136);
}
function seatStudio(people, slots) {
	const used = /* @__PURE__ */ new Set();
	const next = /* @__PURE__ */ new Map();
	for (const a of people) {
		const key = teamIndex(a.role) * SEAT_BLOCK + (a.desk ?? 0) - 1;
		if (a.desk && homes.has(key) && !used.has(key)) {
			used.add(key);
			next.set(a.id, key);
		}
	}
	for (const a of people) {
		const prior = slots.get(a.id);
		if (!next.has(a.id) && prior !== void 0 && prior >= sharedBase && prior < sharedBase + SEAT_BLOCK && !used.has(prior)) {
			next.set(a.id, prior);
			used.add(prior);
		}
	}
	let seat = sharedBase;
	for (const a of people) if (!next.has(a.id)) {
		while (used.has(seat)) seat++;
		next.set(a.id, seat++);
	}
	return next;
}
function studioRows(slots) {
	let rows = 0;
	for (const s of slots.values()) if (s >= sharedBase + 8 && s < sharedBase + SEAT_BLOCK) rows = Math.max(rows, 1 + Math.floor((s - sharedBase - 8) / 8));
	return rows;
}
var studioHeight = (rows) => rows ? 1130 + rows * 136 : 1080;
function studioSpots(slots) {
	const used = new Set(slots.values());
	const spots = [];
	function group(xs, y, purpose, pose, kind) {
		for (const x of xs) spots.push({
			x,
			y,
			purpose,
			pose,
			kind
		});
	}
	group([
		1304,
		1354,
		1404,
		1454,
		1504
	], 166, "coffee");
	group([1588], 394, "books");
	group([
		1265,
		1330,
		1395,
		1460
	], 410, "chat");
	group([1530, 1606], 599, "arcade");
	group([1327, 1388], 276, "sofa", "sofa");
	group([1314, 1389], 541, "demo", "sofa");
	group([245, 308], 687, "rest", "sofa");
	group([1284, 1350], 977, "rest", "sofa");
	group([1539, 1607], 978, "restroom", void 0, "restroom");
	for (const s of spots) if (s.kind === "restroom") s.approach = 64;
	for (const p of balconySpots) spots.push({
		...p,
		x: p.x + 546,
		y: p.y + 50 - (p.y === 402 ? 25 : 0)
	});
	for (let i = 0; i < 4; i++) {
		const d = studioSlot(sharedBase + 4 + i);
		group([d.px], 883, "meeting", void 0, "meeting");
		group([d.px], d.py, "meeting", void 0, "meeting");
		spots.at(-1).converted = used.has(sharedBase + 4 + i);
	}
	return spots;
}
// client/src/sim/janitorMotion.ts
var routine = [
	"sweep",
	"wipe",
	"mug",
	"plant"
];
var times = {
	look: 1350,
	sweep: 4290,
	collect: 1870,
	wipe: 4200,
	mug: 2700,
	plant: 4100,
	settle: 2550
};
var titles = {
	idle: "At the supply cart",
	look: "Checking the aisle",
	sweep: "Sweeping the meeting room",
	collect: "Collecting the dust",
	wipe: "Wiping the lounge table",
	mug: "Collecting a kitchen mug",
	plant: "Checking the balcony herbs",
	settle: "Putting supplies away",
	return: "Returning to the cart",
	walk: "Making the rounds",
	wait: "Waiting for a clear path"
};
function stops(meeting, archive) {
	const home = {
		x: 198,
		y: meeting + 282 + 64
	};
	return {
		home,
		door: {
			x: 302,
			y: home.y
		},
		sweep: {
			x: 486,
			y: meeting + 129,
			face: "east"
		},
		wipe: {
			x: 760,
			y: 302,
			face: "east"
		},
		mug: {
			x: 922,
			y: 111,
			face: "east"
		},
		plant: {
			x: 1140,
			y: 501,
			face: "east"
		},
		scan: archive ? {
			x: archive.x + archive.w / 2,
			y: archive.y + archive.h + 18,
			face: "north"
		} : {
			x: 109,
			y: meeting + 149,
			face: "north"
		},
		images: {
			x: 195,
			y: meeting + 211,
			face: "west"
		}
	};
}
function createJanitor(random = Math.random) {
	let body, points, mode, errand, started, until, retry, goal, spot, job = null, finishDelivery = false, jobStart = 0, atHome = true, returning = false;
	const rounds = [...routine];
	const breaks = [
		"coffee",
		"chat",
		"air",
		"arcade"
	];
	let breakDue = false, nextBreak = 0, look = custodian.look;
	const pose = (name, now, duration = times[name] ?? 1e400) => {
		mode = name;
		started = now;
		until = now + duration;
	};
	function layout(meeting, archive, now, destinations = null) {
		points = destinations ?? stops(meeting, archive);
		body = createPerson({
			...custodian,
			look,
			task: "",
			health: {},
			work: stationFor(void 0)
		}, -1, {
			px: points.home.x,
			py: points.home.y
		}, 0);
		body.direction = "east";
		body.distance = 0;
		breakDue = false;
		retry = 0;
		atHome = true;
		returning = false;
		spot = null;
		goal = null;
		errand = null;
		pose("idle", now, 2100);
	}
	function command(next, now) {
		if (next === job) return;
		finishDelivery = !next && (job?.kind === "store" || job?.kind === "restore") && (!atHome || now - jobStart < 3e3);
		if (finishDelivery) return;
		if (!next || next.kind !== job?.kind) jobStart = now;
		job = next;
		if (!body) return;
		if ((mode === "break" || mode === "wait" && goal?.purpose) && next) {
			body.care = null;
			body.action = { kind: "desk" };
			goal = points.door;
			returning = true;
			pose("wait", now);
			retry = now;
			return;
		}
		if (body.frames && !returning && next?.kind !== errand) {
			body.frames = null;
			goal = points.door;
			returning = true;
			pose("wait", now);
			retry = now + 200;
			return;
		}
		if (!body.frames) {
			if (atHome) pose("idle", now, next ? 1e400 : 3500);
			else if (!next || errand !== next.kind) until = now;
		}
	}
	function travel(plan, people, dest, now, home = false) {
		if (plan.blocked(dest.x, dest.y)) return false;
		const brush = !home && errand === "sweep" ? {
			x: dest.x + 51,
			y: dest.y
		} : null;
		if (brush && plan.blocked(brush.x, brush.y)) return false;
		const targets = [dest, ...brush ? [brush] : []];
		if (people.some((p) => targets.some((t) => intersects(t, p.frames && p.destination ? p.destination : p) || p.seat && intersects(t, p.seat)))) return false;
		const mat = Math.hypot(body.x - points.home.x, body.y - points.home.y) < Math.hypot(points.door.x - points.home.x, points.door.y - points.home.y) - 1 && plan.blocked(body.x, body.y);
		const jumps = home ? {
			launch: mat ? points.door : null,
			landing: points.home
		} : mat ? { launch: points.door } : null;
		const frames = planTrip(plan, body, dest, people, 100, jumps);
		if (!frames?.length) return false;
		if (!home) {
			const baseline = planTrip(plan, body, dest, [], 100, jumps);
			if (!baseline || frames.length > baseline.length + 70) return false;
			if (brush && people.some((p) => p.frames?.slice((p.index ?? 0) + frames.length).some((f) => intersects(f, brush)))) return false;
		}
		if (frames.some((f) => people.some((p) => !p.frames && intersects(p, f)))) return false;
		if (home) body.action = { kind: "desk" };
		goal = dest;
		returning = home;
		atHome = false;
		spot = brush;
		Object.assign(body, {
			frames,
			index: 0,
			destination: home ? points.home : dest
		});
		pose(home ? "return" : "walk", now);
		return true;
	}
	function step(plan, people, now, spots, held) {
		if (!body) return;
		if (finishDelivery && atHome && now - jobStart >= 3e3) command(null, now);
		if (mode === "break" && held?.(body)) return;
		if (body.frames) {
			const f = body.frames[body.index];
			if (people.some((p) => intersects(p.frames?.[p.index ?? 0] ?? p, f))) {
				body.frames = null;
				body.holding = false;
				retry = now + 480;
				pose("wait", now);
				return;
			}
			if (followRoute(body, "janitor")) {
				body.frames = null;
				body.holding = false;
				if (returning) {
					if (job?.kind === "store" || job?.kind === "restore") jobStart = now;
					atHome = true;
					body.atDesk = true;
					returning = false;
					spot = null;
					goal = null;
					errand = null;
					body.direction = "west";
					pose("settle", now);
				} else {
					if (!errand && goal?.purpose && !job) {
						const choice = goal.purpose;
						body.action = {
							kind: "spot",
							spot: choice
						};
						body.atDesk = false;
						body.direction = choice === "air" ? "east" : choice === "arcade" ? "north" : "south";
						pose("break", now, 24e3);
						return;
					}
					if (!goal?.face || !errand) return;
					body.direction = goal.face;
					pose(errand, now, job && job.kind !== errand || !job && !routine.includes(errand) ? 0 : times[errand]);
				}
			}
			return;
		}
		if (now < retry) return;
		if (mode === "wait") {
			if (!returning && now - started > 3e3) {
				goal = points.door;
				returning = true;
			}
			if (goal && !travel(plan, people, goal, now, returning)) retry = now + 800;
			return;
		}
		if (atHome && job) {
			if ((job.kind === "scan" || job.kind === "images") && now - jobStart > 650) {
				errand = job.kind;
				if (!travel(plan, people, points[errand], now)) retry = now + 1500;
			}
			return;
		}
		if (now < until) return;
		if (mode === "settle") pose("idle", now, spots ? breakDue ? 23e3 : 9e3 + random() * 9e3 : 35e3 + random() * 4e4);
		else if (mode === "idle") {
			if (spots && breakDue) {
				breakDue = false;
				for (let i = 0; i < breaks.length; i++) {
					const choice = (nextBreak + i) % breaks.length;
					for (const s of spots) {
						if (s.purpose !== breaks[choice] || s.pose) continue;
						if (travel(plan, people, s, now)) {
							nextBreak = (choice + 1) % breaks.length;
							return;
						}
					}
				}
			}
			pose("look", now);
		} else if (mode === "look") {
			for (let i = 0; i < rounds.length; i++) {
				errand = rounds[i];
				if (travel(plan, people, points[errand], now)) {
					breakDue = true;
					rounds.splice(i, 1);
					rounds.push(errand);
					return;
				}
			}
			errand = null;
			pose("idle", now, 4200);
		} else if (mode === "sweep" && !job) pose("collect", now);
		else if (!travel(plan, people, points.door, now, true)) {
			body.action = { kind: "desk" };
			goal = points.door;
			returning = true;
			retry = now + 800;
			pose("wait", now);
		}
	}
	function frame(now) {
		if (!body) return null;
		const walking = !!body.frames && !body.holding;
		const phase = body.holding || mode === "wait" ? "wait" : mode;
		let direction = body.direction;
		if (atHome) direction = job ? "west" : phase === "look" ? now - started < 480 ? "south" : "east" : phase === "settle" ? "west" : Math.floor((now - started) / 4500) % 3 ? "west" : "south";
		const delivery = atHome && (job?.kind === "store" || job?.kind === "restore");
		const t = now - jobStart;
		const offset = delivery ? Math.max(0, Math.min(54, (t - 250) * .075, (2900 - t) * .075)) : 0;
		const stepping = offset > 0 && offset < 54;
		if (stepping && t > 1500) direction = "east";
		return {
			look,
			breakSpot: body.action.kind === "spot" ? body.action.spot : void 0,
			x: body.x - offset,
			y: body.y,
			direction,
			distance: stepping ? offset : body.distance,
			walking: walking || stepping,
			phase,
			errand,
			elapsed: now - started,
			job: job?.kind,
			jobTime: job ? now - jobStart : 0,
			progress: job?.progress,
			verified: job?.verified,
			skipped: job?.skipped,
			done: job?.done,
			atHome
		};
	}
	return {
		layout,
		command,
		step,
		frame,
		setLook(value = custodian.look) {
			look = value;
			if (body) body.info.look = look;
		},
		get onBreak() {
			return mode === "break" ? body : null;
		},
		get activity() {
			if (mode === "break") return describe(body.action);
			return job?.label ?? titles[body?.holding ? "wait" : mode] ?? "On duty";
		},
		get reservations() {
			return body ? [body, ...spot ? [spot] : []] : [];
		}
	};
}
function balanceWings(caps, zones) {
	let choices = /* @__PURE__ */ new Map([[0, {
		east: /* @__PURE__ */ new Set(),
		moves: 0
	}]]), total = 0;
	for (const [k, cap] of caps.entries()) {
		if (!cap) continue;
		const height = cap / 2 * 112 + 36;
		total += height;
		const next = /* @__PURE__ */ new Map();
		for (const [west, candidate] of choices) for (const side of ["west", "east"]) {
			const left = west + (side === "west" ? height : 0);
			const moves = candidate.moves + Number(!!zones[k]?.cap && zones[k].side !== side);
			if (next.has(left) && next.get(left).moves <= moves) continue;
			const east = new Set(candidate.east);
			if (side === "east") east.add(k);
			next.set(left, {
				east,
				moves
			});
		}
		choices = next;
	}
	let best = /* @__PURE__ */ new Set(), score = 1e400;
	for (const [west, { east, moves }] of choices) {
		const cost = Math.max(west, total - west) + moves * 13;
		if (cost < score) {
			score = cost;
			best = east;
		}
	}
	return best;
}
// client/src/world/interns.ts
function mentorFor(agent, roster) {
	const host = agent.intern && agent.mentorId && roster.get(agent.mentorId);
	return host && host.provider === agent.provider && host.id !== agent.id ? host : null;
}
function seatTeam(people, slots, normalSeat) {
	const roster = new Map(people.map((a) => [a.id, a]));
	const children = /* @__PURE__ */ new Map();
	for (const person of people) {
		const host = mentorFor(person, roster);
		if (!host) continue;
		if (!children.has(host.id)) children.set(host.id, []);
		children.get(host.id).push(person);
	}
	const seen = /* @__PURE__ */ new Set();
	function assign(person, anchor) {
		if (seen.has(person.id)) return;
		seen.add(person.id);
		if (anchor === void 0) normalSeat(person.id, person.role);
		else {
			const base = Math.floor(anchor / SEAT_BLOCK) * SEAT_BLOCK;
			const used = new Set(slots.values());
			if (slots.has(person.id)) used.delete(slots.get(person.id));
			const distance = (seat) => Math.hypot((Math.floor(seat / 2) - Math.floor(anchor / 2)) * 112 * 1.32, (seat % 2 - anchor % 2) * 130);
			let best;
			for (let seat = base; seat < base + SEAT_BLOCK; seat++) {
				if (used.has(seat)) continue;
				if (best === void 0 || distance(seat) < distance(best)) best = seat;
				if (seat % 2 && seat > anchor && !used.has(seat) && !used.has(seat - 1)) break;
			}
			const current = slots.get(person.id);
			if (current !== void 0 && current >= base && current < base + SEAT_BLOCK && distance(current) <= 200) best = current;
			if (best === void 0) normalSeat(person.id, person.role);
			else slots.set(person.id, best);
		}
		for (const child of children.get(person.id) ?? []) assign(child, slots.get(person.id));
	}
	for (const person of people) if (!mentorFor(person, roster)) assign(person);
	for (const person of people) assign(person);
}
// client/src/sim/assignments.ts
function createAssignments() {
	const jobs = /* @__PURE__ */ new Map();
	function observe(people, clock) {
		const roster = new Map(people.map((a) => [a.id, a]));
		for (const [id, job] of jobs) {
			const a = roster.get(id);
			if (!a || mentorFor(a, roster)?.id !== job.host) jobs.delete(id);
		}
		for (const a of people) {
			const host = mentorFor(a, roster);
			if (!host) continue;
			const old = jobs.get(a.id);
			if (a.state === "busy") {
				const start = a.health?.turn_start || 0;
				if (!old || old.finished || start && start > (old.start || old.since)) jobs.set(a.id, {
					host: host.id,
					start,
					since: a.updated ?? 0,
					phase: "receive",
					metLive: host.state !== "recent"
				});
				else if (start) old.start = start;
				if (host.state !== "recent") jobs.get(a.id).metLive = true;
			} else if (old && !old.finished) {
				const end = a.health?.completed_at;
				if (!(a.provider === "Claude" && a.state === "idle" || a.state === "recent" && end && end >= (old.since || old.start || 0)) || host.state === "unknown" || host.state === "recent" && (!old.metLive || !host.health?.completed_at)) {
					jobs.delete(a.id);
					continue;
				}
				old.finished = true;
				old.phase = "report";
				old.deadline = clock + 75e3;
			}
		}
		retain(people);
	}
	function retain(people) {
		const staying = /* @__PURE__ */ new Set();
		for (const [id, j] of jobs) if (j.finished) {
			staying.add(id);
			staying.add(j.host);
		}
		let changed = false;
		for (const a of people) {
			const hold = staying.has(a.id) && a.state === "recent";
			if (hold !== !!a.handoff) changed = true;
			if (hold) a.handoff = true;
			else delete a.handoff;
		}
		return changed;
	}
	function release(people, actors, clock) {
		let removed = false;
		const waiting = /* @__PURE__ */ new Set();
		for (const [id, job] of jobs) {
			if (!job.finished) continue;
			const actor = actors.get(id);
			if (clock < job.deadline && (job.phase !== "return" || !actor?.atDesk || actor.path.length)) waiting.add(job.host);
		}
		for (const [id, job] of jobs) if (job.finished && !waiting.has(job.host)) {
			jobs.delete(id);
			removed = true;
		}
		return removed && retain(people);
	}
	function requests(actors) {
		const queue = [];
		for (const [id, job] of jobs) {
			if (job.phase !== "receive" && job.phase !== "report") continue;
			const actor = actors.get(id), host = actors.get(job.host);
			if (!host || !actor) continue;
			const key = (p) => p.info.provider + "|" + p.id;
			queue.push({
				from: key(actor),
				to: key(host),
				kind: job.phase,
				visit: true,
				assignment: true
			});
		}
		return queue.sort((a, b) => Number(b.kind === "report") - Number(a.kind === "report"));
	}
	function delivered(id, visit) {
		const job = jobs.get(id);
		if (job && job.host === visit.host && job.phase === visit.assignment) {
			job.phase = job.finished ? "return" : "working";
			if (job.finished) {
				for (const sibling of jobs.values()) if (sibling.finished && sibling.host === job.host) sibling.deadline = visit.until + 75e3;
			}
		}
	}
	return {
		observe,
		release,
		requests,
		delivered,
		jobs
	};
}
// client/src/sim/dogMotion.ts
var available = (p) => !!p && "info" in p && isAvailable(p, "greeting");
var distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
var cycle = [
	"visit",
	"lounge",
	"fetch",
	"nap",
	"visit",
	"terrace",
	"arcade"
];
function createDog(actors = /* @__PURE__ */ new Map()) {
	const bond = createPetBond();
	let together = false;
	const friends = friendships(actors, "dog");
	let target, visits;
	const dog = {
		x: 0,
		y: 0,
		direction: "south",
		distance: 0,
		index: 0,
		frames: null,
		path: [],
		destination: {
			x: 0,
			y: 0
		},
		happyUntil: 0,
		action: "watch",
		activity: "",
		since: 0,
		friend: null,
		paw: false,
		ball: null
	};
	let shake = false;
	let places, cursor, next, lastFriend, requested, invitation, game, returning;
	function settle(action, activity, now, duration, direction = "south") {
		target = null;
		Object.assign(dog, {
			action,
			activity,
			since: now,
			direction,
			moving: false,
			frames: null,
			index: 0,
			friend: null,
			paw: false,
			ball: null
		});
		next = now + duration;
	}
	function layout(persistent, now) {
		const offset = persistent ? kitchenOffset : {
			x: 0,
			y: 0
		};
		places = {
			lounge: {
				x: 942 + offset.x,
				y: 337 + offset.y
			},
			east: {
				x: 1028 + offset.x,
				y: 322 + offset.y
			},
			nap: {
				x: 725 + offset.x,
				y: 307 + offset.y
			},
			terrace: {
				x: 1190 + (persistent ? 546 : 0),
				y: 212 + (persistent ? 50 : 0)
			},
			arcade: {
				x: 906 + offset.x,
				y: 499 + (persistent ? 110 : 0)
			}
		};
		cursor = -1;
		visits = 0;
		shake = false;
		together = requested = false;
		invitation = game = returning = lastFriend = null;
		Object.assign(dog, places.lounge, {
			y: 308 + offset.y,
			distance: 0,
			happyUntil: 0
		});
		settle("watch", "Watching the lounge", now, 1400);
	}
	layout(false, 0);
	function walk(plan, others, now, end, action, activity, pace = 105) {
		if (plan.blocked(end.x, end.y) || others.some((p) => intersects(end, p.frames && p.destination ? p.destination : p))) return false;
		const frames = planTrip(plan, dog, end, others, pace);
		if (!frames?.length) return false;
		settle(action, activity, now, 0);
		Object.assign(dog, {
			destination: end,
			frames
		});
		return true;
	}
	let nextStaffVisit = 0;
	function visit(plan, others, now, catVisitor, onBreak = false) {
		const people = others.filter(available).filter((p) => p.slot === -1 ? now >= nextStaffVisit && p.id !== catVisitor : !onBreak).filter((p) => !others.some((o) => o.visit?.host === p.id));
		const explore = visits % 3 === 2;
		const score = (p) => distance(p, dog) + (key(p) === lastFriend ? 5e3 : 0) + (explore ? friends.score(p) ? 2400 : 0 : -60 * friends.score(p));
		for (const p of people.sort((a, b) => score(a) - score(b)).slice(0, 4)) {
			const side = dog.x > p.x ? 1 : -1;
			for (const sign of [side, -side]) if (walk(plan, others, now, {
				x: p.x + sign * 48,
				y: p.y + (p.atDesk ? 32 : 12)
			}, "approach", "Going to say hello", 126)) {
				dog.friend = p.id;
				target = key(p);
				return true;
			}
		}
		return false;
	}
	function fetch(plan, others, now) {
		for (const dx of [
			-128,
			128,
			-90,
			90,
			74
		]) {
			const end = {
				x: dog.x + dx,
				y: dog.y
			};
			if ([
				.125,
				.25,
				.375,
				.5,
				.625,
				.75,
				.875
			].some((t) => {
				const point = {
					x: dog.x + dx * t,
					y: dog.y
				};
				return plan.blocked(point.x, point.y) || others.some((p) => intersects(point, p));
			})) continue;
			if (!walk(plan, others, now, end, "chase", "Chasing the ball", 146)) continue;
			returning = {
				x: dog.x,
				y: dog.y
			};
			dog.ball = {
				from: dog.x,
				to: end.x,
				y: end.y
			};
			dog.direction = dx < 0 ? "west" : "east";
			return true;
		}
		return false;
	}
	function arrive(now, other, cat) {
		const action = dog.action;
		if (action === "approach" && available(other) && key(other) === target && distance(dog, other) < 62) {
			settle("greet", (shake ? "Shaking paws with " : "Getting a scratch from ") + other.info.developer.split(" ")[0], now, 4200, other.x < dog.x ? "west" : "east");
			dog.friend = other.id;
			target = key(other);
			dog.paw = shake;
			shake = !shake;
		} else if (action === "lounge" && cat) {
			settle("invite", "Waiting for a playmate", now, together ? 36e3 : 22e3, "west");
			invitation = {
				x: dog.x - 106,
				y: dog.y,
				until: next,
				requested: together
			};
			together = false;
		} else if (action === "ready") settle("watch", "Ready to fetch", now, 160);
		else if (action === "chase") settle("pickup", "Picking up the ball", now, 640, dog.direction);
		else if (action === "carry") settle("proud", "Bringing the ball back", now, 2100);
		else if (action === "nap") settle("sleep", "Napping by the sofa", now, 12500, "east");
		else if (action === "terrace") settle("sniff", "Sniffing around the terrace", now, 6300, "east");
		else settle("watch", action === "arcade" ? "Watching the arcade" : "Watching the lounge", now, 2600);
	}
	function step(plan, others, now, cat, careRequested = false, catVisitor = null) {
		const other = dog.friend != null ? others.find((p) => p.id === dog.friend) : null;
		if (dog.frames) {
			const point = dog.frames[dog.index];
			if (others.some((p) => intersects(point, p) && !intersects(dog, p))) {
				returning = null;
				settle("watch", "Waiting for the aisle to clear", now, 800);
				return;
			}
			if (followRoute(dog, "dog")) arrive(now, other, cat);
			return;
		}
		if (dog.action === "greet") {
			if (!available(other) || key(other) !== target || distance(dog, other) > 62) settle("watch", "Watching the office", now, 700);
			else if (now >= next) {
				if (other.slot === -1) nextStaffVisit = now + 34e3;
				else friends.record(other, dog.paw ? "shake" : "scratch");
				lastFriend = target;
				visits++;
				settle("watch", "Watching the office", now, 0);
			}
		}
		if (invitation) {
			if (!cat || now >= next) {
				invitation = null;
				settle("watch", "Watching the lounge", now, 800);
			} else if (!cat.frames && !cat.care && !careRequested && cat.mode === "join" && distance(cat, invitation) < 1) {
				const kind = nextGame(bond.count, bond.score);
				const { verb, duration } = games[kind];
				settle(kind, verb + " the cat", now, duration, "west");
				game = {
					x: cat.x,
					y: cat.y,
					kind
				};
				Object.assign(cat, {
					direction: "east",
					playing: true,
					mode: "game",
					activity: verb + " the dog",
					next: next + 4400
				});
				invitation = null;
			}
		}
		if (game) {
			const interrupted = !cat || cat.frames || cat.care || careRequested || distance(game, cat) > 1;
			if (!interrupted && now < next) return;
			if (!interrupted) bond.finish(game.kind);
			if (cat?.playing) {
				cat.playing = false;
				if (!cat.frames && !cat.care) {
					cat.mode = "idle";
					cat.activity = "Watching the lounge";
					cat.next = Math.min(cat.next, now + (careRequested ? 0 : 1200));
				}
			}
			game = null;
			settle("watch", "Watching the lounge", now, 0);
		}
		if (now < dog.happyUntil || now < next) return;
		if (returning) {
			const to = returning;
			returning = null;
			if (walk(plan, others, now, to, "carry", "Returning the ball", 119)) return;
		}
		if (together && cat) {
			for (const end of [places.east, places.lounge]) {
				if (distance(dog, end) < 2) {
					dog.action = "lounge";
					arrive(now, null, cat);
					return;
				}
				if (walk(plan, others, now, end, "lounge", "Heading to the lounge to play")) return;
			}
			together = false;
			settle("watch", "The lounge is busy", now, 1800);
			return;
		}
		if (requested) {
			if (distance(dog, places.lounge) > 2 && walk(plan, others, now, places.lounge, "ready", "Heading to the lounge for fetch")) return;
			requested = false;
			if (cycle[cursor % cycle.length] === "fetch") cursor++;
			if (fetch(plan, others, now)) return;
			settle("watch", "No room to fetch here", now, 1700);
			return;
		}
		if (cursor === -1) {
			cursor = 0;
			if (cat && !cat.frames && !cat.care && distance(dog, places.lounge) < 60 && walk(plan, others, now, places.east, "lounge", "Bringing a ball to the lounge")) return;
		}
		if (now >= nextStaffVisit && visit(plan, others, now, catVisitor, true)) return;
		const action = cycle[cursor++ % cycle.length];
		if (action === "visit" ? visit(plan, others, now, catVisitor) : action === "fetch" ? fetch(plan, others, now) : walk(plan, others, now, places[action], action, "Exploring the office")) return;
		if (action === "lounge" && distance(places.lounge, dog) < 2) {
			dog.action = "lounge";
			arrive(now, null, cat);
			return;
		}
		settle("watch", "Watching the office", now, 850);
	}
	function pose() {
		const { x, y, direction, moving, distance, happyUntil, action, since, friend, paw, ball } = dog;
		return {
			x,
			y,
			direction,
			moving,
			distance,
			happyUntil,
			action,
			since,
			friend,
			paw,
			ball
		};
	}
	return {
		dog,
		friends,
		bond,
		get pairStatus() {
			return game ? dog.action : invitation ? "invite" : together || dog.action === "lounge" ? "queued" : "";
		},
		playTogether(now) {
			if (game || invitation || together) return;
			together = true;
			if (!dog.frames && !returning && dog.action !== "greet") next = now;
		},
		layout,
		step,
		pose,
		get invitation() {
			return invitation;
		},
		get requested() {
			return requested;
		},
		hold(p) {
			return dog.friend === p.id && (dog.action === "greet" || dog.action === "approach") && available(p);
		},
		request(now) {
			requested = true;
			if (!dog.frames && !game && !returning && !invitation && dog.action !== "greet") next = now;
		}
	};
}
// client/src/world/navigation.ts
function front(seat) {
	if (seat.kind === "restroom") return {
		x: seat.x,
		y: seat.y + (seat.approach ?? 48)
	};
	if (!seat.pose) return {
		x: seat.x,
		y: seat.y
	};
	const lift = seat.pose === "swing" || seat.pose === "hammock" ? 38 : 16;
	return {
		x: seat.x,
		y: seat.y + lift
	};
}
var step = 5;
function push(q, id, score) {
	let i = q.length;
	while (i > 0) {
		const parent = i - 1 >> 1;
		if (q[parent].score <= score) break;
		q[i] = q[parent];
		i = parent;
	}
	q[i] = {
		id,
		score
	};
}
function pop(q) {
	const first = q[0], last = q.pop();
	if (q.length) {
		let i = 0;
		while (2 * i + 1 < q.length) {
			let child = 2 * i + 1;
			if (q[child + 1]?.score < q[child].score) child++;
			if (q[child].score >= last.score) break;
			q[i] = q[child];
			i = child;
		}
		q[i] = last;
	}
	return first.id;
}
function floorPlan(height, width = 1320, top = 59, bottom = 44) {
	const columns = Math.ceil(width / step);
	const cell = (x, y) => Math.round(y / step) * columns + Math.round(x / step);
	const point = (i) => ({
		x: i % columns * step,
		y: Math.floor(i / columns) * step
	});
	const moves = [
		1,
		-1,
		columns,
		-columns,
		columns + 1,
		columns - 1,
		1 - columns,
		-1 - columns
	];
	const heuristic = (a, b) => {
		const x = Math.abs(a % columns - b % columns), y = Math.abs(Math.floor(a / columns) - Math.floor(b / columns));
		return x + 1.32 * y - .664 * Math.min(x, y);
	};
	const size = columns * Math.ceil(height / step);
	const walls = new Uint8Array(size);
	const chairs = [];
	function chair(x, y) {
		chairs.push({
			x,
			y
		});
	}
	function fill(map, x1, y1, x2, y2) {
		const start = Math.max(0, Math.ceil(x1 / step)), end = Math.min(columns, Math.floor(x2 / step) + 1);
		for (let j = Math.max(0, Math.ceil(y1 / step)); j <= Math.min(size / columns - 1, Math.floor(y2 / step)); j++) map.fill(1, j * columns + start, j * columns + end);
	}
	function solid(x, y, w, h) {
		fill(walls, x - 16, y - 19, x + w + 16, y + h - 7);
	}
	fill(walls, 0, 0, width, top);
	fill(walls, 0, 0, 37, height);
	fill(walls, width - 32, 0, width, height);
	fill(walls, 0, height - bottom, width, height);
	function route(from, to, people = []) {
		const map = walls.slice();
		for (const { x, y } of chairs) {
			const atSeat = (p) => Math.abs(p.x - x) < 33 && Math.abs(p.y - y) < 24;
			if (!atSeat(from) && !atSeat(to)) fill(map, x - 31, y - 22, x + 31, y + 12);
		}
		for (const p of people) fill(map, p.x - 44, p.y - 35, p.x + 44, p.y + 35);
		function nearest(p) {
			const center = cell(p.x, p.y);
			if (map[center] === 0) return center;
			for (let radius = 1; radius <= 2; radius++) for (let x = -radius; x <= radius; x++) for (let y = -radius; y <= radius; y++) {
				const n = center + y * columns + x;
				if (map[n] === 0) return n;
			}
			return -1;
		}
		const start = nearest(from), goal = nearest(to);
		if (start < 0 || goal < 0) return null;
		function clear(a, b) {
			let i = a;
			const dx = b % columns - a % columns, dy = Math.floor(b / columns) - Math.floor(a / columns);
			const sx = Math.sign(dx), sy = Math.sign(dy) * columns;
			for (let x = 1, y = 1; i !== b;) {
				const d = x * Math.abs(dy) - y * Math.abs(dx);
				if (d === 0 && (map[i + sx] === 1 || map[i + sy] === 1)) return false;
				if (d <= 0) {
					i += sx;
					x += 2;
				}
				if (d >= 0) {
					i += sy;
					y += 2;
				}
				if (map[i] === 1) return false;
			}
			return true;
		}
		if (clear(start, goal)) return [{
			x: to.x,
			y: to.y
		}];
		const costs = new Float32Array(size).fill(1e400), parent = new Int32Array(size);
		const q = [];
		costs[start] = 0;
		push(q, start, 0);
		while (q.length) {
			const i = pop(q);
			if (i === goal) {
				const back = [i];
				while (back.at(-1) !== start) back.push(parent[back.at(-1)]);
				const path = [];
				for (let j = back.length - 1; j > 0;) {
					let k = j - 1;
					while (k > 0 && clear(back[j], back[k - 1])) k--;
					path.push(point(back[k]));
					j = k;
				}
				path[path.length - 1] = {
					x: to.x,
					y: to.y
				};
				return path;
			}
			if (map[i] === 2) continue;
			map[i] = 2;
			for (const move of moves) {
				const n = i + move;
				if (map[n]) continue;
				const diagonal = Math.abs(move) !== 1 && Math.abs(move) !== columns;
				if (diagonal) {
					const side = move - Math.sign(move) * columns;
					if (map[i + side] === 1 || map[n - side] === 1) continue;
				}
				const next = costs[i] + (diagonal ? 1.656 : Math.abs(move) === 1 ? 1 : 1.32);
				if (next >= costs[n] - 1e-4) continue;
				costs[n] = next;
				parent[n] = i;
				push(q, n, next + heuristic(n, goal));
			}
		}
		return null;
	}
	return {
		solid,
		chair,
		route,
		blocked: (x, y) => walls[cell(x, y)] === 1
	};
}
// client/src/world/placements.ts
var lounge = {
	divider: [
		686,
		177,
		422
	],
	sofa: [
		738,
		196,
		174
	],
	lamp: [707, 240],
	shelf: [
		992,
		184,
		92,
		4
	],
	table: [
		784,
		277,
		111,
		28
	]
};
var arcade = {
	divider: [
		689,
		371,
		412
	],
	sofa: [
		720,
		401,
		170
	],
	table: [
		756,
		490,
		93,
		26
	],
	lamp: [928, 527]
};
var studioWalls = [
	[105, 285],
	[479, 160],
	[727, 170],
	[982, 73]
];
var lab = {
	sofa: [
		201,
		657,
		154
	],
	lamp: [179, 714],
	table: [
		61,
		908,
		473,
		50
	],
	corner: [
		1247,
		947,
		147
	],
	shelf: [
		1256,
		716,
		130,
		1
	],
	divider: [
		1245,
		673,
		401
	],
	meetingLamp: [538, 1010]
};
function* extraDesks({ west, east, archive, meeting }) {
	for (const [x, bottom] of [[28, west], [344, east]]) {
		const start = bottom + (Math.abs((archive?.x ?? -100) - x) < 10 ? 108 : 8);
		for (let y = start; y + 92 < meeting; y += 104) yield {
			x,
			y
		};
	}
}
function* hallWalls(height) {
	for (const x of [
		6,
		670,
		1104
	]) for (const [top, bottom] of x === 6 ? [[40, height - 16]] : x === 670 ? [
		[50, 111],
		[169, 212],
		[280, 309],
		[366, 530],
		...Array.from(readingRows(washroomTop(height)), ({ y }) => [y, y + 57]),
		[height - 145, height - 110],
		[height - 37, height - 22]
	] : [[38, 530], [591, height - 20]]) if (bottom > top) yield {
		x,
		top,
		bottom
	};
}
function* stations(rows) {
	yield* homes.keys();
	for (let i = 0; i < 4; i++) yield sharedBase + i;
	for (let i = 0; i < rows * 8; i++) yield sharedBase + 8 + i;
}
function furniture(items, dx = 0, dy = 0) {
	function place(kind, x, y, w, h) {
		items.push({
			kind,
			footprint: [
				x + dx,
				y + dy,
				w,
				h
			]
		});
	}
	const chair = (x, y) => place("chair", x, y, 0, 0);
	return {
		solid: (...rect) => place("wall", ...rect),
		chair,
		desk: ({ x, y }, studio = false) => {
			place("desk", x, y + 6, 108, studio ? 47 : 53);
			chair(x + 53, y + 52);
		},
		divider: (x, y, w) => place("wall", x, y, w, 24),
		shelf: (x, y, w, rows) => place("shelf", x, y, w, rows * 29 + 25),
		sofa: (x, y, w) => place("sofa", x, y, w, 49),
		table: (x, y, w, d) => place("table", x, y, w, d + 21),
		lamp: (x, y) => place("lamp", x - 9, y - 8, 18, 9)
	};
}
function common(items, studio, height) {
	const a = furniture(items, studio ? kitchenOffset.x : 0, studio ? kitchenOffset.y : 0);
	a.solid(699, 3, 390, 109);
	a.divider(...lounge.divider);
	a.sofa(...lounge.sofa);
	a.lamp(...lounge.lamp);
	a.shelf(...lounge.shelf);
	a.table(...lounge.table);
	a.solid(1066, 343, 30, 20);
	const b = studio ? furniture(items, 548, 110) : a;
	b.divider(...arcade.divider);
	b.sofa(...arcade.sofa);
	b.table(...arcade.table);
	b.lamp(...arcade.lamp);
	for (const x of [950, 1026]) b.solid(x, 391, 65, 85);
	b.solid(1069, 514, 24, 15);
	const terrace = furniture(items, studio ? 546 : 0, studio ? 50 : 0);
	for (const [x, y, w, h] of [
		[
			1172,
			122,
			122,
			66
		],
		[
			1162,
			245,
			136,
			100
		],
		[
			1160,
			442,
			141,
			89
		],
		[
			1162,
			540,
			59,
			55
		],
		[
			1240,
			560,
			57,
			55
		],
		[
			1198,
			621,
			54,
			42
		],
		[
			1162,
			700,
			134,
			studio ? 310 : height - 700
		]
	]) {
		const cut = studio ? Math.max(0, 1169 - x) : 0;
		terrace.solid(x + cut, y, w - cut, h);
	}
}
function flexItems(options) {
	const { height, meeting: y, counterTop = y + 238, archive, zones, slot, helpersVisible = true } = options;
	const items = [];
	const { desk, solid, sofa, shelf, divider, chair, table, lamp } = furniture(items);
	common(items, false, height);
	for (const zone of zones) for (let i = 0; i < (zone.cap ?? 0); i++) desk(slot(zone.k * SEAT_BLOCK + i));
	for (const { x, y } of extraDesks(options)) for (const dx of [8, 138]) desk({
		x: x + dx,
		y: y + 14
	});
	if (archive) solid(archive.x, archive.y, archive.w, archive.h);
	const top = washroomTop(height);
	for (const { x, y, i } of readingRows(top)) {
		sofa(x, y, 172);
		shelf(i % 2 ? 730 : 942, y, 119, 2);
	}
	divider(689, top - 30, 412);
	sofa(704, top + 1, 145);
	solid(864, top - 7, 236, 83);
	divider(28, y - 7, 580);
	solid(193, y, 247, 23);
	solid(560, y + 194, 26, 20);
	for (let x = 230; x < 440; x += 63) {
		chair(x, y + 69);
		chair(x, y + 187);
	}
	table(201, y + 90, 236, 65);
	if (archive?.y !== y + 32) shelf(45, y + 26, 110, 3);
	solid(489, y - 2, 99, 26);
	lamp(159, y + 218);
	if (helpersVisible) for (const m of flexRooms(counterTop)) solid(m.x, m.y + 12, m.w, m.h - 12);
	else for (let at = y + 245; at + 66 < height - 25; at += 83) {
		sofa(59, at, 164);
		shelf(354, at, 137, 1);
	}
	for (const { x, top, bottom } of hallWalls(height)) solid(x, top, 16, bottom - top + 8);
	divider(6, height - 29, 606);
	divider(688, height - 29, 430);
	return items;
}
function studioItems(rows) {
	const items = [];
	const { solid, desk, chair, sofa, lamp, table } = furniture(items);
	common(items, true, studioHeight(rows));
	for (const [y, len] of studioWalls) solid(1656, y, 14, len);
	solid(447, 305, 76, 88);
	solid(1056, 302, 83, 94);
	solid(428, 511, 124, 120);
	solid(421, 511, 7, 136);
	solid(1039, 527, 108, 185);
	sofa(...lab.sofa);
	lamp(...lab.lamp);
	solid(268, 797, 229, 46);
	for (let j = 0; j < 4; j++) {
		chair(118 + j * 122, 883);
		chair(studioSlot(sharedBase + 4 + j).px, 981);
	}
	table(...lab.table);
	lamp(...lab.meetingLamp);
	for (const m of studioRooms) solid(m.x, m.y + 12, m.w, m.h - 12);
	solid(1409, 931, 236, 74);
	sofa(...lab.corner);
	if (rows) {
		solid(0, 1068, 550, 12);
		solid(656, 1068, 1264, 12);
		solid(1176, 1080, 744, studioHeight(rows) - 1080);
	}
	for (const id of stations(rows)) desk(studioSlot(id), true);
	return items;
}
function navigation(items, plan) {
	for (const { kind, footprint } of items) if (kind === "chair") plan.chair(footprint[0], footprint[1]);
	else plan.solid(...footprint);
	return plan;
}
var studioPlan = (rows) => navigation(studioItems(rows), floorPlan(studioHeight(rows), 1866, 125, 30));
var flexPlan = (options) => navigation(flexItems(options), floorPlan(options.height));
// client/src/world/seating.ts
function flexDestinations() {
	return [
		...[
			755,
			805,
			855,
			905,
			955
		].map((x) => ({
			x,
			y: 119,
			purpose: "coffee"
		})),
		{
			x: 965,
			y: 267,
			purpose: "books"
		},
		{
			x: 750,
			y: 349,
			purpose: "chat"
		},
		{
			x: 815,
			y: 349,
			purpose: "chat"
		},
		{
			x: 885,
			y: 349,
			purpose: "chat"
		},
		{
			x: 1020,
			y: 341,
			purpose: "books"
		},
		{
			x: 764,
			y: 455,
			purpose: "meeting"
		},
		{
			x: 826,
			y: 455,
			purpose: "meeting"
		},
		{
			x: 890,
			y: 455,
			purpose: "meeting"
		},
		{
			x: 953,
			y: 455,
			purpose: "meeting"
		},
		{
			x: 764,
			y: 580,
			purpose: "meeting"
		},
		{
			x: 826,
			y: 580,
			purpose: "meeting"
		},
		{
			x: 890,
			y: 580,
			purpose: "meeting"
		},
		{
			x: 953,
			y: 580,
			purpose: "meeting"
		},
		{
			x: 983,
			y: 496,
			purpose: "arcade"
		},
		{
			x: 1036,
			y: 504,
			purpose: "demo"
		}
	];
}
function compactTeamSeats(slots, dynamicWorkforce) {
	for (let k = 0; k < TEAMS.length; k++) {
		let entries = [...slots].filter(([id, v]) => Math.floor(v / SEAT_BLOCK) === k).sort((a, b) => a[1] - b[1]), limit = Math.max(dynamicWorkforce ? 0 : 4, Math.ceil(entries.length / 2) * 2), base = k * SEAT_BLOCK, used = new Set(entries.map(([id, v]) => v));
		for (let [id, v] of entries) {
			if (v - base < limit) continue;
			let i = base;
			while (used.has(i) && i < base + limit) i++;
			if (i < base + limit) {
				used.delete(v);
				used.add(i);
				slots.set(id, i);
			}
		}
	}
}
function arrangeZones(persistent, slots, zones, zoneSignature) {
	if (persistent) {
		const rows = studioRows(slots);
		const changed = zoneSignature !== "studio:" + rows;
		zoneSignature = "studio:" + rows;
		zones = [{
			side: "persistent",
			rows
		}];
		return {
			zones,
			zoneSignature,
			changed
		};
	}
	let caps = TEAMS.map((t, k) => {
		let max = -1;
		for (let v of slots.values()) if (Math.floor(v / SEAT_BLOCK) === k) max = Math.max(max, v % SEAT_BLOCK);
		return max < 0 ? 0 : Math.ceil((max + 1) / 2) * 2;
	});
	const best = balanceWings(caps, zones);
	let ys = [100, 100];
	zones = TEAMS.map((t, k) => {
		let side = best.has(k) ? 1 : 0, cap = caps[k], y = ys[side], height = cap ? cap / 2 * 112 + 26 : 0, zone = {
			...t,
			k,
			cap,
			x: side ? 344 : 28,
			width: 266,
			y,
			height,
			side: side ? "east" : "west"
		};
		if (cap) ys[side] += height + 10;
		return zone;
	});
	let sig = zones.map((z) => z.cap + z.side[0]).join(",");
	let changed = sig !== zoneSignature;
	zoneSignature = sig;
	return {
		zones,
		zoneSignature,
		changed
	};
}
function seatAllocator(slots, id, role) {
	let base = teamIndex(role) * SEAT_BLOCK;
	if (slots.has(id) && Math.floor(slots.get(id) / SEAT_BLOCK) * SEAT_BLOCK === base) return slots.get(id);
	slots.delete(id);
	let used = new Set(slots.values()), i = base;
	while (used.has(i)) i++;
	slots.set(id, i);
	return i;
}
function roomSpace({ persistent, slots, zones, agents, helpersVisible = true, helperOffset = 282 }) {
	const data = { agents };
	const flexSpots = flexDestinations();
	function slot(i) {
		if (persistent) return studioSlot(i);
		let k = Math.floor(i / SEAT_BLOCK), j = i % SEAT_BLOCK, z = zones[k], col = j % 2, row = Math.floor(j / 2), x = (z?.x || 28) + 8 + col * 130, y = (z?.y || 100) + 30 + row * 112;
		return {
			x,
			y,
			px: x + 53,
			py: y + 52,
			side: z?.side || "west",
			role: TEAMS[k]?.id || "flex"
		};
	}
	function wingBottom(side) {
		return Math.max(100, ...zones.filter((z) => z.cap && z.side === side).map((z) => z.y + z.height));
	}
	function meetingY() {
		if (persistent) return 800;
		return Math.max(390, wingBottom("west") + 12, wingBottom("east") + 12);
	}
	function historyAgents() {
		return data.agents.filter((a) => !hasDesk(a)).sort((a, b) => a.developer.localeCompare(b.developer));
	}
	function archiveLocation() {
		if (persistent) return studioArchive;
		let west = wingBottom("west"), east = wingBottom("east"), left = west <= east, bottom = Math.min(west, east);
		if (meetingY() - bottom >= 105) return {
			x: left ? 34 : 350,
			y: bottom + 8,
			w: 250,
			h: 92,
			cols: 6
		};
		return {
			x: 38,
			y: meetingY() + 32,
			w: 134,
			h: 154,
			cols: 4
		};
	}
	function officeHeight() {
		if (persistent) return studioHeight(zones[0]?.rows ?? 0);
		return Math.max(766, helpersVisible ? counterTop() + 134 : meetingY() + 286);
	}
	function counterTop() {
		if (persistent) return 795;
		return meetingY() + helperOffset;
	}
	let spots = flexSpots.slice();
	function updateSpots() {
		const height = officeHeight();
		if (persistent) {
			spots = studioSpots(slots);
			return;
		}
		spots = flexSpots.slice();
		spots.push(...sofaSpots(height), ...doors.map((x) => ({
			x,
			y: washroomTop(height) + 40,
			kind: "restroom",
			purpose: "restroom"
		})), ...balconySpots);
		for (let s of spots) if (s.purpose === "meeting") {
			if (s.originalX === void 0) {
				s.originalX = s.x;
				s.originalY = s.y;
			}
			s.kind = "meeting";
			s.x = s.originalX - 534;
			s.y = s.originalY + meetingY() - 390;
		}
	}
	updateSpots();
	return {
		slot,
		wingBottom,
		meetingY,
		historyAgents,
		archiveLocation,
		officeHeight,
		counterTop,
		spots
	};
}
// client/src/sim/simulation.ts
function createSimulation({ reportActivity = () => {}, background = true, petNames = defaultPetNames, pets = {
	cat: true,
	dog: true
}, random = Math.random, nowMs = Date.now } = {}) {
	let persistent = false, plan, space;
	const origin = {
		x: 0,
		y: 0
	};
	const slot = (i) => space.slot(i), meetingY = () => space.meetingY(), archiveLocation = () => space.archiveLocation();
	const historyAgents = () => data.agents.filter((a) => !hasDesk(a));
	let spots = [];
	const nap = () => persistent ? studioNap : {
		x: 875,
		y: 220
	};
	const kitchen = () => persistent ? kitchenOffset : origin;
	const idleDeskActivities = [
		"building",
		"video",
		"web",
		"puzzle",
		"article"
	];
	const janitor = createJanitor(random);
	const staff = createStaffMotion();
	let staffOptions;
	const petHosts = () => {
		const p = janitor.onBreak;
		return p ? new Map([[p.id, p], ...staff.actors]) : staff.actors;
	};
	const actors = /* @__PURE__ */ new Map();
	const companion = createDog(actors);
	const breaks = createBreaks({
		startWalk,
		settleDirection,
		returnToDesk
	}, random);
	const { dog } = companion;
	const reservations = () => [
		...janitor.reservations,
		...staff.actors.values(),
		...pets.dog ? [dog] : []
	];
	const assignments = createAssignments();
	const onFloor = (info) => hasDesk(info) && info.state !== "unknown";
	let equipmentKey = "", dynamicWorkforce = false;
	const cat = {
		frames: null,
		index: 0,
		destination: {
			x: 875,
			y: 220
		},
		x: 875,
		y: 220,
		direction: "east",
		path: [],
		mode: "nap",
		activity: "Napping on the sofa",
		next: 2500,
		desk: null,
		cycle: 0
	};
	let data = { agents: [] }, slots = /* @__PURE__ */ new Map(), selected = null, events = {}, links = [], paused = true, layoutHeight = 0, clock = 0;
	const care = createCatCare(cat, actors, assignments, slot, startWalk, returnToDesk, kitchen, petHosts);
	let hadArchive = false, zones = [], zoneSignature = "";
	const nextSlot = (id, role) => seatAllocator(slots, id, role);
	function rebuildZones() {
		const layout = arrangeZones(persistent, slots, zones, zoneSignature);
		zones = layout.zones;
		zoneSignature = layout.zoneSignature;
		return layout.changed;
	}
	function updateSpots() {
		space = roomSpace({
			persistent,
			slots,
			zones,
			agents: data.agents,
			helperOffset: 282
		});
		spots = space.spots;
		updateStaff();
	}
	function updateStaff() {
		if (!staffOptions || !space) return;
		janitor.setLook(staffOptions.looks?.["staff:janitor"]);
		staff.layout(persistent, space.counterTop(), staffOptions.accounting, clock, staffOptions.looks);
	}
	function rebuildPlan() {
		layoutHeight = space.officeHeight();
		plan = persistent ? studioPlan(zones[0].rows) : flexPlan({
			height: layoutHeight,
			meeting: meetingY(),
			counterTop: space.counterTop(),
			west: space.wingBottom("west"),
			east: space.wingBottom("east"),
			archive: historyAgents().length ? archiveLocation() : null,
			zones,
			slot
		});
	}
	function settleDirection(actor, arriving = false) {
		actor.frames = null;
		actor.seat = null;
		const spot = spots[actor.spot];
		actor.edge = spot?.pose ? front(spot) : null;
		actor.door = null;
		actor.seatedAt = arriving ? clock : -1e400;
		actor.leaving = null;
		if (actor.ownerWait && actor.meetingStanding) actor.direction = "west";
		else if (purpose(actor.action) === "restroom") actor.direction = "north";
		else if (purpose(actor.action) === "meeting") actor.direction = actor.y < meetingY() + 128 ? "south" : "north";
		else if (purpose(actor.action) === "coffee" || purpose(actor.action) === "smoke") actor.direction = "south";
		else if (actor.atDesk || purpose(actor.action) === "arcade" || purpose(actor.action) === "books") actor.direction = "north";
		else if (purpose(actor.action) === "air") actor.direction = "east";
		else actor.direction = "south";
	}
	let studioSignature = {}, seatCacheLoaded = false, seatSignature = "";
	function loadSeats(ids) {
		if (background || seatCacheLoaded) return;
		seatCacheLoaded = true;
		try {
			let o = JSON.parse(localStorage.getItem("incubator-seat-v2") || "{}"), used = /* @__PURE__ */ new Set();
			for (let [id, i] of Object.entries(o)) if (ids.has(id) && typeof i === "number" && Number.isInteger(i) && i >= 0 && i < TEAMS.length * SEAT_BLOCK && !used.has(i)) {
				slots.set(id, i);
				used.add(i);
			}
		} catch (e) {}
	}
	function saveSeats() {
		const str = JSON.stringify(persistent ? studioSignature : Object.fromEntries(slots));
		if (str !== seatSignature) {
			seatSignature = str;
			if (background || persistent) return;
			try {
				localStorage.setItem("incubator-seat-v2", str);
			} catch (e) {}
		}
	}
	function needsOwner(a) {
		return !a.handoff && (a.health?.signal === "user" || a.health?.signal === "possible_reply");
	}
	function pickSpot(actor) {
		const used = new Set([...actors.values()].filter((x) => x !== actor && (x.info.state === "idle" || x.ownerWait)).map((x) => x.spot));
		let reserved = [...actors.values()].some((x) => needsOwner(x.info));
		const free = spots.map((_, i) => i).filter((i) => !used.has(i) && !spots[i].converted && !reservations().some((p) => intersects(p, spots[i]) || p.frames && p.destination && intersects(p.destination, spots[i])) && ![...actors.values()].some((p) => p !== actor && p.x === spots[i].x && p.y === spots[i].y) && i !== actor.spot && (!reserved || spots[i].kind !== "meeting"));
		return free.length ? free[Math.floor(random() * free.length)] : -1;
	}
	function ownerSeats() {
		let list = spots.map((s, i) => ({
			...s,
			spot: i
		})).filter((s) => s.kind === "meeting" && !s.converted).sort((a, b) => a.x - b.x || a.y - b.y);
		if (persistent) return list;
		for (let y of [87, 143]) for (let x of [
			488,
			542,
			596
		]) list.push({
			x,
			y: meetingY() + y,
			kind: "meeting",
			purpose: "meeting",
			spot: -1,
			standing: true
		});
		return list;
	}
	function waitSeatAt(i, actor) {
		let list = ownerSeats();
		if (i < list.length) return list[i];
		const d = slot(actor.slot);
		return {
			x: d.px,
			y: d.py,
			kind: "meeting",
			purpose: "waiting",
			overflow: true,
			spot: -1,
			standing: true
		};
	}
	function startWalk(actor, seat) {
		const current = spots.find((s) => s.x === actor.x && s.y === actor.y);
		actor.leaving = current?.pose ? {
			pose: current.pose,
			at: clock,
			edge: front(current)
		} : null;
		actor.door = current?.kind === "restroom" ? front(current) : null;
		actor.departure = clock;
		actor.destination = front(seat);
		actor.seat = seat.pose ? seat : null;
		actor.path = [actor.destination];
		actor.frames = null;
		actor.retryAt = 0;
		actor.index = 0;
	}
	function sendToSpot(actor, immediate = false) {
		if (actor.ownerWait || needsOwner(actor.info)) return;
		let deskHome = slot(actor.slot), stayAtDesk = immediate ? ![...actors.values()].some((x) => x !== actor && x.info.state === "idle" && x.atDesk) || actor.slot % 3 === 0 : random() < .38;
		let s, n = -1;
		if (!stayAtDesk) {
			n = pickSpot(actor);
			if (n < 0) stayAtDesk = true;
		}
		if (stayAtDesk) s = {
			x: deskHome.px,
			y: deskHome.py,
			purpose: idleDeskActivities[Math.floor(random() * idleDeskActivities.length)]
		};
		else s = spots[n];
		actor.spot = n;
		actor.action = {
			kind: "spot",
			spot: s.purpose
		};
		actor.atDesk = stayAtDesk;
		actor.wait = clock + 1e4 + random() * 22e3;
		if (immediate || paused || Math.hypot(s.x - actor.x, s.y - actor.y) < 2) {
			actor.x = s.x;
			actor.y = s.y;
			actor.path = [];
			settleDirection(actor);
			return;
		}
		startWalk(actor, s);
	}
	function returnToDesk(actor, immediate = false) {
		actor.visit = null;
		let d = slot(actor.slot);
		actor.ownerWait = false;
		actor.meetingSeat = -1;
		actor.meetingStanding = false;
		actor.spot = -1;
		actor.action = {
			kind: "walk",
			to: "desk"
		};
		actor.atDesk = true;
		if (immediate || paused) {
			actor.frames = null;
			actor.leaving = null;
			actor.x = d.px;
			actor.y = d.py;
			actor.path = [];
			actor.direction = "north";
			actor.action = { kind: "desk" };
			settleDirection(actor);
			return;
		}
		startWalk(actor, {
			x: d.px,
			y: d.py
		});
	}
	function arrangeApprovalWaiters(resized) {
		let waiting = [...actors.values()].filter((a) => needsOwner(a.info)).sort((a, b) => Number(b.info.health?.signal === "user") - Number(a.info.health?.signal === "user") || a.info.developer.localeCompare(b.info.developer)), used = /* @__PURE__ */ new Set();
		for (let actor of waiting) if (Number.isInteger(actor.meetingSeat) && actor.meetingSeat >= 0 && !used.has(actor.meetingSeat)) used.add(actor.meetingSeat);
		else actor.meetingSeat = -1;
		for (let actor of waiting) if (actor.meetingSeat < 0) {
			let i = 0;
			const seats = ownerSeats();
			while (used.has(i) || i < seats.length && reservations().some((p) => intersects(p, seats[i]))) i++;
			actor.meetingSeat = i;
			used.add(i);
		}
		for (let actor of actors.values()) {
			if (!needsOwner(actor.info)) {
				if (actor.ownerWait) {
					actor.ownerWait = false;
					actor.meetingSeat = -1;
					actor.meetingStanding = false;
					actor.spot = -1;
					if (actor.info.state === "idle") sendToSpot(actor, resized || paused);
					else returnToDesk(actor, resized || paused);
				} else if (waiting.length && actor.info.state === "idle" && actor.spot >= 0 && spots[actor.spot]?.kind === "meeting") sendToSpot(actor, resized || paused);
				continue;
			}
			let s = waitSeatAt(actor.meetingSeat, actor), mustMove = !actor.ownerWait || resized || actor.atDesk !== !!s.overflow || purpose(actor.action) !== s.purpose || persistent && actor.spot !== s.spot || !actor.path.length && Math.hypot(actor.x - s.x, actor.y - s.y) > 2;
			actor.ownerWait = true;
			actor.meetingStanding = !!s.standing;
			actor.atDesk = !!s.overflow;
			actor.spot = s.spot;
			actor.action = {
				kind: "await-owner",
				spot: s.purpose === "waiting" ? "waiting" : "meeting",
				seat: actor.meetingSeat
			};
			actor.wait = 1e400;
			if (mustMove) {
				if (actor.justArrived || resized || paused) {
					actor.x = s.x;
					actor.y = s.y;
					actor.path = [];
					settleDirection(actor);
				} else startWalk(actor, s);
			}
		}
		for (let actor of actors.values()) actor.justArrived = false;
	}
	function sync() {
		const before = persistent ? JSON.stringify(Object.fromEntries(slots)) : seatSignature;
		const active = [...actors.values()].filter((p) => p.frames).map((p) => [p, p.frames]);
		const hasArchive = historyAgents().length > 0;
		const ids = new Set(data.agents.filter(hasDesk).map((x) => x.id));
		if (!persistent) loadSeats(ids);
		const nextIds = new Map(data.agents.filter((a) => a.employee && hasDesk(a)).map((a) => [a.employee, a.id]));
		const movedActors = [];
		for (const [id, actor] of actors) {
			if (!persistent || !actor.info.employee) continue;
			const next = nextIds.get(actor.info.employee);
			if (next === id) continue;
			if (cat.care?.who === id) care.end(clock, true);
			catMotion.forget(id);
			actors.delete(id);
			if (next) {
				actor.id = next;
				actor.visit = null;
				movedActors.push(actor);
			}
		}
		for (const actor of movedActors) actors.set(actor.id, actor);
		for (let id of slots.keys()) if (!ids.has(id)) slots.delete(id);
		if (cat.care && !ids.has(cat.care.who) && !petHosts().has(cat.care.who)) care.end(clock, true);
		for (let id of actors.keys()) if (!ids.has(id)) actors.delete(id);
		let ordered = data.agents.filter(hasDesk).sort((a, b) => a.developer.localeCompare(b.developer));
		if (persistent) slots = seatStudio(ordered, slots);
		else {
			seatTeam(ordered, slots, nextSlot);
			compactTeamSeats(slots, dynamicWorkforce);
		}
		const nextEquipment = ordered.map((a) => slots.get(a.id) + ":" + a.role + ":" + JSON.stringify(a.deskStyle)).join("|");
		let resized = rebuildZones(), changed = JSON.stringify(Object.fromEntries(slots)) !== before || equipmentKey !== nextEquipment;
		if (persistent) {
			const record = studioRecording(ordered, slots);
			studioSignature = record.signature;
			zones[0].shared = record.shared;
		}
		equipmentKey = nextEquipment;
		updateSpots();
		if (resized || !persistent && hadArchive !== hasArchive || !janitor.reservations.length) janitor.layout(meetingY(), hasArchive ? archiveLocation() : null, clock, persistent ? studioStops : null);
		if (resized) {
			breaks.reset(clock);
			catMotion.reset(clock);
			companion.layout(persistent, clock);
		}
		if (persistent) {
			for (const p of actors.values()) if (spots[p.spot]?.converted) returnToDesk(p, true);
		}
		for (let a of ordered) {
			let i = slots.get(a.id), d = slot(i), actor = actors.get(a.id);
			if (!actor) {
				actor = createPerson(a, i, d, clock + random() * 7e3);
				actors.set(a.id, actor);
				if (a.state === "idle" && !needsOwner(a)) sendToSpot(actor, true);
			} else {
				let prior = actor.info.state, moved = actor.slot !== i;
				actor.info = a;
				actor.slot = i;
				const transitioning = prior !== a.state && !a.handoff && !assignments.jobs.get(a.id)?.finished;
				if (actor.care && (moved || resized || needsOwner(a) || transitioning || a.handoff || assignments.jobs.get(a.id)?.finished)) {
					care.end(clock, true);
					if (!actor.atDesk && !moved && !resized && !needsOwner(a) && !transitioning) returnToDesk(actor);
				}
				if (moved || resized || needsOwner(a) || transitioning) actor.visit = null;
				if (moved || resized) {
					actor.frames = null;
					actor.leaving = null;
					actor.x = d.px;
					actor.y = d.py;
					actor.atDesk = true;
					actor.path = [];
				}
				if (needsOwner(a) || actor.ownerWait) continue;
				if (moved || resized || transitioning) {
					if (a.state === "idle") sendToSpot(actor, moved || resized || paused);
					else if (a.state !== "unknown" && prior === "idle" && !moved && !resized && !actor.atDesk) returnToDesk(actor, paused);
					else {
						actor.path = [];
						actor.leaving = null;
						actor.x = d.px;
						actor.y = d.py;
						actor.action = { kind: "desk" };
						actor.spot = -1;
						actor.atDesk = true;
						settleDirection(actor);
					}
				}
			}
		}
		arrangeApprovalWaiters(resized);
		if (active.some(([p, frames]) => p.frames !== frames || !p.path.length)) for (const p of actors.values()) {
			p.frames = null;
			p.retryAt = 0;
		}
		if (resized || changed || hadArchive !== hasArchive || !plan || layoutHeight !== space.officeHeight()) rebuildPlan();
		hadArchive = hasArchive;
		saveSeats();
	}
	let elapsed = 0;
	function obstacles() {
		const items = reservations();
		if (pets.cat && (cat.frames || !cat.desk && cat.y !== nap().y)) items.push(cat);
		return items;
	}
	const visits = createVisits({
		actors,
		assignments,
		returnToDesk,
		needsOwner,
		startWalk,
		obstacles
	});
	const visitStep = (people, replay = null) => visits.step(people, {
		clock,
		links,
		plan
	}, replay);
	function move(dt) {
		elapsed += dt;
		while (elapsed >= 40) {
			elapsed -= 40;
			clock += 40;
			moveStep();
		}
	}
	function moveStep() {
		if (visits.due(clock) && assignments.release(data.agents, actors, clock)) {
			frames.invalidate();
			sync();
		}
		schedule({
			actors,
			clock,
			assignments,
			onFloor,
			pets,
			catMotion,
			plan,
			persistent,
			spots,
			reservations,
			companion,
			visitStep,
			breaks,
			obstacles,
			needsOwner,
			sendToSpot,
			returnToDesk,
			janitor,
			staff,
			cat,
			dog,
			care,
			studioIdleWait,
			settleDirection
		});
	}
	const catMotion = createCatMotion({
		random,
		cat,
		care,
		actors,
		staff: petHosts,
		slot,
		nap,
		kitchen
	});
	function selectedReplay() {
		return !!selected && data.agents.find((a) => a.id === selected && !hasDesk(a) && a.event);
	}
	function studioIdleWait() {
		let n = 0, b = 0;
		for (const a of actors.values()) {
			if (a.info.state === "recent" || a.info.state === "unknown") continue;
			n++;
			if (a.info.state === "busy") b++;
		}
		const quiet = 1 - b / Math.max(1, n);
		return 9e3 + random() * 13e3 + quiet * 1e4;
	}
	let activity = {
		label: "",
		work: "",
		favorites: [],
		pairStatus: "",
		meetings: 0,
		petScore: 0
	};
	const bonds = (pet) => pet === "dog" ? companion.friends : care.friends;
	function describe$1() {
		const actor = selected ? actors.get(selected) : void 0;
		const replay = selectedReplay();
		const work = actor && working(actor) ? actor.info.work.label : replay && replay.work.label || "";
		const pairStatus = pets.cat && pets.dog ? companion.pairStatus : "";
		const meetings = companion.bond.count, petScore = companion.bond.score;
		const playing = games[pairStatus];
		const label = actor?.social ? socialLabel(actor.social, clock, activities[actor.social.kind].label) : selected === "dog" ? clock < dog.happyUntil ? "Enjoying some pets" : companion.requested ? "Fetch requested" : playing ? playing.verb + " " + petNames.cat : dog.activity : selected === "cat" ? (playing ? playing.verb + " " + petNames.dog : cat.activity) + (care.request ? care.request === "pet" ? " · Pets requested" : " · Meal requested" : "") : replay ? "Log replay" : work ? "At desk" : actor?.path.length ? actor.visit ? actor.visit.assignment ? describe(actor.action) : "Walking to " + actors.get(actor.visit.host)?.info.developer : "Walking around" : actor && dog.action === "greet" && actor.id === dog.friend ? (dog.paw ? "Shaking paws with " : "Petting ") + petNames.dog : actor ? describe(actor.action, petNames.cat) : "";
		const favorites = selected === "cat" || selected === "dog" ? bonds(selected).favorites().map((p) => friendshipKey(p.info)) : [];
		if (pairStatus !== activity.pairStatus || meetings !== activity.meetings || petScore !== activity.petScore || label !== activity.label || work !== activity.work || favorites.length !== activity.favorites.length || favorites.some((id, i) => id !== activity.favorites[i])) {
			activity = {
				label,
				work,
				favorites,
				pairStatus,
				meetings,
				petScore
			};
			reportActivity(activity);
		}
	}
	const frames = createFrameBuffer(background, nowMs);
	function record(force = false, display = false) {
		return frames.record({
			agents: data.agents,
			care,
			actors: staff.actors.size ? new Map([...actors, ...staff.actors]) : actors,
			janitor,
			clock,
			companion: pets.dog ? companion : null,
			breaks,
			zones,
			seatSignature,
			cat: pets.cat ? cat : null,
			visitor: catMotion.visitor
		}, force, display);
	}
	return {
		syncSocial: breaks.sync,
		inviteCoworker(a, b) {
			if (paused) return "Resume the live floor to invite a coworker.";
			return breaks.invite(a, b, [...actors.values()].filter((p) => onFloor(p.info)), clock);
		},
		syncPetBond(count, score) {
			companion.bond.sync(count, score);
			describe$1();
		},
		playTogether() {
			if (!pets.cat || !pets.dog || paused) return;
			companion.playTogether(clock);
			describe$1();
		},
		syncFriends(scores, pet = "cat") {
			bonds(pet).sync(scores);
			describe$1();
		},
		friendScores: (pet = "cat") => bonds(pet).scores(),
		command(job) {
			janitor.command(job, clock);
		},
		capture: frames.capture,
		flush: frames.flush,
		frame() {
			return record(false, true);
		},
		advance(dt) {
			move(dt);
			record(background);
			if (!background) describe$1();
		},
		recording(force = false) {
			if (force) record(true);
			return frames.recent();
		},
		initialize() {
			if (!background) care.friends.load();
		},
		petDog() {
			if (!pets.dog || paused) return;
			dog.happyUntil = clock + 2600;
			describe$1();
		},
		playFetch() {
			if (!pets.dog || paused) return;
			companion.request(clock);
			describe$1();
		},
		requestCare(kind) {
			if (!pets.cat || paused) return;
			care.queue(kind, clock);
			describe$1();
		},
		queueVisit(edge) {
			if (paused) return false;
			const people = [...actors.values()].filter((a) => a.info.state !== "unknown");
			const sender = people.find((p) => p.info.provider + "|" + p.id === edge.from);
			if (!sender || sender.visit) return false;
			visitStep(people, edge);
			return !!sender.visit;
		},
		feed(agents, employees = [], mode = "persistent") {
			const useStudioLayout = mode === "persistent" && !!employees?.length;
			if (persistent !== useStudioLayout) {
				care.end(clock, true);
				actors.clear();
				slots.clear();
				zones = [];
				zoneSignature = "";
				seatSignature = "";
				seatCacheLoaded = false;
				persistent = useStudioLayout;
			}
			dynamicWorkforce = !persistent && !!employees?.length;
			const people = floorPeople(agents, employees, mode);
			const styles = new Map((employees ?? []).filter((p) => p.deskStyle).map((p) => [p.key, p.deskStyle]));
			frames.invalidate();
			data = { agents: people.map((a) => {
				const role = classifyRole(a);
				const event = events[a.provider + "|" + a.id];
				return {
					...a,
					deskStyle: a.employee ? styles.get(a.employee) : void 0,
					role,
					event,
					work: stationFor(role, event?.kind)
				};
			}) };
			assignments.observe(data.agents, clock);
			sync();
			describe$1();
			return persistent ? studioSignature : Object.fromEntries(slots);
		},
		setOptions(options) {
			if (options.staff && (options.staff.accounting !== staffOptions?.accounting || options.staff.looks !== staffOptions?.looks)) {
				staffOptions = options.staff;
				updateStaff();
			}
			const next = options.presence;
			if (next && (pets.cat !== next.cat || pets.dog !== next.dog)) {
				if (pets.cat !== next.cat || cat.playing) {
					if (!next.cat) care.cancel(clock);
					catMotion.reset(clock);
				}
				if (pets.dog !== next.dog || companion.pairStatus) companion.layout(persistent, clock);
				pets = next;
			}
			if (options.petNames) petNames = options.petNames;
			links = options.links ?? [];
			if (events !== options.events) {
				frames.invalidate();
				events = options.events ?? {};
				for (const a of data.agents) {
					a.event = events[a.provider + "|" + a.id];
					a.work = stationFor(a.role, a.event?.kind);
				}
			}
			selected = options.selected ?? null;
			paused = options.paused;
			describe$1();
		},
		inherit(id, seat) {
			if (persistent) return false;
			const a = actors.get(id);
			if (!a || a.info.desk || !Number.isInteger(seat) || seat < 0 || Math.floor(seat / SEAT_BLOCK) !== teamIndex(a.info.role)) return false;
			for (const [other, value] of slots) if (other !== id && seat === value) return false;
			slots.set(id, seat);
			sync();
			return slots.get(id) === seat;
		},
		destroy() {
			frames.flush();
		}
	};
}
// client/src/film/film.ts
var hasVisit = (s) => !!(s.gathering || s.interaction || s.dogInteraction || s.petVisit);
function encoder(publish) {
	let batch = [], events = [], previous = /* @__PURE__ */ new Map(), layout = "", cast = "";
	function flush() {
		if (batch.length) publish(JSON.stringify({
			version: 2,
			frames: batch,
			events
		}), events.length > 0);
		events = [];
		batch = [];
		previous.clear();
		layout = cast = "";
	}
	function append(s) {
		if (batch.length && s.at - batch.at(-1).at > .4) flush();
		const next = s.signature + "|" + s.zones.map((z) => z.side[0]).join("") + JSON.stringify(s.zones[0]?.shared);
		if (next !== layout && batch.length) flush();
		const row = {
			at: s.at,
			clock: s.clock,
			kitten: s.kitten,
			dog: s.dog,
			janitor: s.janitor,
			visitor: s.visitor ?? null,
			poses: []
		};
		if (hasVisit(s)) {
			const { gathering, petVisit, dogInteraction, interaction } = s;
			const event = { index: batch.length };
			if (gathering) event.gathering = gathering;
			if (petVisit) event.petVisit = petVisit;
			if (dogInteraction) event.dogInteraction = dogInteraction;
			if (interaction) event.interaction = interaction;
			events.push(event);
		}
		if (!batch.length) {
			row.version = 2;
			row.staff = s.staff;
			row.zones = s.zones;
			row.signature = s.signature;
			layout = next;
		}
		const roster = JSON.stringify(s.cast);
		if (roster !== cast) {
			row.cast = s.cast;
			cast = roster;
		}
		for (const [id, pose] of s.poses) {
			const raw = JSON.stringify(pose);
			if (raw !== previous.get(id)) {
				previous.set(id, raw);
				row.poses.push([id, pose]);
			}
		}
		batch.push(row);
		if (hasVisit(s) || batch.length >= 32 || s.at - batch[0].at >= 4) flush();
	}
	return {
		append,
		flush
	};
}
// client/src/entries/recorder.ts
var writer = encoder((body) => process.stdout.write(body + "\n"));
var floor, options, scores, dogScores, petBond, social, agents = [], employees = [], last = performance.now(), received = 0;
var input = createInterface({ input: process.stdin });
input.on("line", (line) => {
	const { feed, events, links, office, ...updates } = JSON.parse(line);
	const key = office?.layout;
	const reset = !floor || key !== options;
	if (reset) {
		writer.flush();
		floor?.destroy();
		floor = createSimulation({ pets: office });
		floor.capture(writer.append);
		options = key;
	}
	if (updates.petBond) petBond = updates.petBond;
	if (petBond && (updates.petBond || reset)) floor.syncPetBond(petBond.count, petBond.score);
	if (updates.social) social = updates.social;
	if (social && (updates.social || reset)) floor.syncSocial(social);
	if (updates.dogScores) dogScores = updates.dogScores;
	if (dogScores && (updates.dogScores || reset)) floor.syncFriends(dogScores, "dog");
	if (updates.scores) scores = updates.scores;
	if (scores && (updates.scores || reset)) floor.syncFriends(scores);
	if (feed) {
		employees = updates.employees ?? [];
		agents = feed.map((a) => acquireRole(a, agents.find((prev) => prev.id === a.id)));
	}
	if (reset || feed) floor.feed(agents, employees, office?.layout);
	floor.setOptions({
		presence: office,
		staff: {
			accounting: true,
			looks: updates.staffLooks
		},
		events,
		links,
		paused: false
	});
	received = Date.now();
});
var timer = setInterval(() => {
	const now = performance.now(), dt = Math.min(250, now - last);
	last = now;
	if (floor && Date.now() - received < 12e3) floor.advance(dt);
	else writer.flush();
}, 125);
input.on("close", () => {
	clearInterval(timer);
	writer.flush();
});
export {};
