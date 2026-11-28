import { Box2, Box3, Vector2, Vector3 } from "three";
import type { Camera, Object3D, Raycaster } from "three";

export function sceneItemId(object: Object3D): string | undefined {
  let node: Object3D | null = object;
  while (node) {
    if (typeof node.userData.vibecatiaSelection === "string") return node.userData.vibecatiaSelection;
    node = node.parent;
  }
}

export function sceneItems(root: Object3D) {
  const items = new Map<string, Object3D[]>();
  root.traverse(object => {
    const id = object.userData.vibecatiaSelection;
    if (typeof id !== "string") return;
    const group = items.get(id) ?? [];
    group.push(object);
    items.set(id, group);
  });
  return items;
}

export function isVisible(object: Object3D) {
  let node: Object3D | null = object;
  while (node) {
    if (!node.visible) return false;
    node = node.parent;
  }
  return true;
}

export function nearestItems(root: Object3D, ray: Raycaster) {
  const items = new Set<string>();
  for (const hit of ray.intersectObject(root, true)) {
    if (!isVisible(hit.object)) continue;
    const id = sceneItemId(hit.object);
    if (id) items.add(id);
  }
  return [...items];
}

export function itemBounds(objects: Iterable<Object3D>) {
  const bounds = new Box3();
  for (const object of objects) {
    if (isVisible(object)) bounds.expandByObject(object, true);
  }
  return bounds;
}

export function boxedItems(root: Object3D, start: Vector2, end: Vector2, ray: Raycaster, camera: Camera, through: boolean) {
  const crossing = start.x > end.x;
  const rectangle = new Box2().setFromPoints([start, end]);
  const candidates = new Map<string, Box2>();
  const projection = new Vector3();
  const point = new Vector2();
  for (const [id, objects] of sceneItems(root)) {
    const box = new Box2();
    const bounds = itemBounds(objects);
    if (bounds.isEmpty()) continue;
    for (const x of [bounds.min.x, bounds.max.x]) {
      for (const y of [bounds.min.y, bounds.max.y]) {
        for (const z of [bounds.min.z, bounds.max.z]) {
          projection.set(x, y, z).project(camera);
          if (projection.z >= -1 && projection.z <= 1) box.expandByPoint(point.set(projection.x, projection.y));
        }
      }
    }
    if (box.isEmpty()) continue;
    if (crossing ? rectangle.intersectsBox(box) : rectangle.containsBox(box)) candidates.set(id, box.intersect(rectangle));
  }
  if (through) return [...candidates.keys()];
  const visible = new Set<string>();
  for (const box of candidates.values()) {
    const size = box.getSize(new Vector2());
    for (const x of [0.08, 0.25, 0.5, 0.75, 0.92]) {
      for (const y of [0.08, 0.25, 0.5, 0.75, 0.92]) {
        point.set(box.min.x + size.x * x, box.min.y + size.y * y);
        ray.setFromCamera(point, camera);
        const front = nearestItems(root, ray)[0];
        if (front && candidates.has(front)) visible.add(front);
      }
    }
    if (visible.size === candidates.size) break;
  }
  return [...visible];
}
