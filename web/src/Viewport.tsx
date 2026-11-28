import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import type { DatumFrame, EdgeSelection, FacePick, FaceSelection, PickedSurface, Point3 } from "./api";
import type { FieldDisplay } from "./analysis";
import { boxedItems, isVisible, itemBounds, nearestItems, sceneItemId, sceneItems } from "./sceneItems";

function dispose(object: THREE.Object3D) {
  object.traverse((child) => {
    if (child instanceof THREE.Mesh || child instanceof THREE.Line || child instanceof THREE.Points) {
      child.geometry.dispose();
      const materials = Array.isArray(child.material) ? child.material : [child.material];
      for (const material of materials) material.dispose();
    }
  });
}

export type ViewportItems = {
  names: Record<string, string>;
  selected: string[];
  hidden: string[];
  through: boolean;
  choose: (ids: string[], additive: boolean) => void;
};

type ViewportProps = {
  mesh: ArrayBuffer | null;
  pick?: (event: FacePick) => void;
  pickLines?: boolean;
  selection?: FaceSelection | PickedSurface | EdgeSelection | null;
  pickHint?: string;
  twoSided?: boolean;
  field?: FieldDisplay | null;
  label?: string;
  drag?: { origin: Point3; move: (delta: Point3) => void; hint: string };
  datum?: DatumFrame;
  datumScale?: number;
  guideLines?: Point3[][];
  pickGuide?: (index:number) => void;
  highlightedGuide?:number;
  reflection?: "zebra" | "lines";
  marks?: { id: string; position: Point3; text: string }[];
  orientation?: { direction: ViewOrientation };
  items?: ViewportItems;
  emptyMessage?: string;
};

const orientationLabels = { iso: "等轴", front: "前视", top: "俯视", right: "右视", fit: "适合显示" };
type Orientation = keyof typeof orientationLabels;
export type ViewOrientation = Exclude<Orientation, "fit">;

function fromScene(point: THREE.Vector3, scale: number): Point3 {
  return [point.x * scale, -point.z * scale, point.y * scale];
}

function toScene([x, y, z]: Point3, scale = 1) {
  return new THREE.Vector3(x / scale, z / scale, -y / scale);
}

function datumGuide(frame: DatumFrame, span: number) {
  const group = new THREE.Group();
  group.position.copy(toScene(frame.origin, 1000));
  const size = span / 1000;
  function line(points: THREE.Vector3[], color: string) {
    const geometry = new THREE.BufferGeometry().setFromPoints(points);
    group.add(new THREE.Line(geometry, new THREE.LineBasicMaterial({ color, depthTest: false })));
  }
  const dot = new THREE.Mesh(new THREE.SphereGeometry(size / 24, 12, 8),
    new THREE.MeshBasicMaterial({ color: "#087d91", depthTest: false }));
  group.add(dot);
  const z = frame.direction ? toScene(frame.direction) : null;
  if (z) line([z.clone().multiplyScalar(frame.kind === "axis" ? -size : 0), z.clone().multiplyScalar(size)], "#2672b9");
  if (z && frame.x_direction) {
    const x = toScene(frame.x_direction);
    const y = new THREE.Vector3().crossVectors(z, x);
    line([new THREE.Vector3(), x.clone().multiplyScalar(size)], "#b44a38");
    line([new THREE.Vector3(), y.clone().multiplyScalar(size)], "#358348");
    if (frame.kind === "plane") {
      const corners = [[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]].map(([a, b]) =>
        x.clone().multiplyScalar(a * 0.62 * size).addScaledVector(y, b * 0.62 * size));
      line(corners, "#087d91");
    }
  }
  group.renderOrder = 3;
  return group;
}

function fieldMesh({ data, quantity, scale, maximum }: FieldDisplay) {
  const geometry = new THREE.BufferGeometry();
  const positions: number[] = [];
  const colors: number[] = [];
  const color = new THREE.Color();
  data.positions.forEach(([x, y, z], index) => {
    const [dx, dy, dz] = data.displacements[index];
    positions.push((x + dx * scale) / 1000, (z + dz * scale) / 1000, -(y + dy * scale) / 1000);
    const value = quantity === "stress" ? data.stress_mpa[index] : Math.hypot(dx, dy, dz);
    const ratio = maximum > 0 ? Math.min(1, value / maximum) : 0;
    color.setHSL((1 - ratio) * 0.62, 0.8, 0.5);
    colors.push(color.r, color.g, color.b);
  });
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
  geometry.setIndex(data.triangles.flat());
  return new THREE.Mesh(geometry, new THREE.MeshBasicMaterial({ vertexColors: true, side: THREE.DoubleSide }));
}

function reflectionMaterial(mode: NonNullable<ViewportProps["reflection"]>) {
  return new THREE.ShaderMaterial({
    side: THREE.DoubleSide, uniforms: { lineWidth: { value: mode === "zebra" ? 0 : 0.88 } },
    vertexShader: `varying vec3 eye; varying vec3 normalAtPoint;
      void main() {
        vec4 point = modelViewMatrix * vec4(position, 1.0);
        eye = -point.xyz;
        normalAtPoint = normalMatrix * normal;
        gl_Position = projectionMatrix * point;
      }`,
    fragmentShader: `uniform float lineWidth; varying vec3 eye; varying vec3 normalAtPoint;
      void main() {
        vec3 faceNormal = normalize(normalAtPoint) * (gl_FrontFacing ? 1.0 : -1.0);
        vec3 reflected = reflect(-normalize(eye), faceNormal);
        float wave = sin(28.0 * dot(reflected, normalize(vec3(0.7, 0.8, 0.3))));
        float width = max(fwidth(wave), 0.015);
        float band = smoothstep(lineWidth - width, lineWidth + width, wave);
        gl_FragColor = vec4(mix(vec3(0.03, 0.06, 0.08), vec3(0.91, 0.96, 0.99), band), 1.0);
      }`,
  });
}

export function Viewport({ mesh, pick, pickLines = false, selection, pickHint, twoSided, field, drag, datum, datumScale = 20, guideLines, pickGuide, highlightedGuide, reflection, marks,
  orientation, items, emptyMessage = "生成预览后可查看三维模型。", label = "CAD 三维视口" }: ViewportProps) {
  const viewport = useRef<HTMLDivElement>(null);
  const sceneState = useRef<{ scene: THREE.Scene; canvas: HTMLCanvasElement; draw: (object?: THREE.Object3D) => void } | null>(null);
  const displayed = useRef<THREE.Object3D | null>(null);
  const markerLayer = useRef<HTMLDivElement>(null);
  const markerValues = useRef(marks);
  markerValues.current = marks;
  const viewCommand = useRef<(direction: Orientation) => void>(() => {});
  const pickHandler = useRef(pick);
  const guideLayer = useRef<THREE.Group | null>(null);
  const guideHandler = useRef(pickGuide);
  guideHandler.current = pickGuide;
  pickHandler.current = pick;
  const allowLinePick = useRef(pickLines);
  allowLinePick.current = pickLines;
  const dragHandler = useRef(drag);
  dragHandler.current = drag;
  const itemHandler = useRef(items);
  itemHandler.current = items;
  const cameraControls = useRef<OrbitControls | null>(null);
  const [region, setRegion] = useState<{ left: number; top: number; width: number; height: number; crossing: boolean } | null>(null);
  const [alternatives, setAlternatives] = useState<{ x: number; y: number; ids: string[]; additive: boolean } | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const [sceneVersion, setSceneVersion] = useState(0);
  const [error, setError] = useState("");
  const [rendererAttempt, setRendererAttempt] = useState(0);
  useEffect(() => {
    const target = viewport.current;
    if (!target) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true });
    } catch {
      setError("无法启动三维视图。请启用浏览器硬件加速，或使用支持 WebGL 2 的浏览器。");
      return;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.domElement.setAttribute("aria-label", label);
    target.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color("#edf1f3");
    const camera = new THREE.PerspectiveCamera(38, 1, 0.001, 10000);
    camera.position.set(0.15, 0.12, 0.19);
    const controls = new OrbitControls(camera, renderer.domElement);
    cameraControls.current = controls;
    controls.mouseButtons = {
      LEFT: pickHandler.current || itemHandler.current || dragHandler.current ? null : THREE.MOUSE.ROTATE,
      MIDDLE: THREE.MOUSE.ROTATE, RIGHT: THREE.MOUSE.PAN,
    };
    controls.zoomToCursor = true;
    const ground = new THREE.GridHelper(0.28, 28, "#8b9ba7", "#cfdae0");
    const axes = new THREE.AxesHelper(0.035);
    scene.add(ground, axes);
    const directions = {
      iso: new THREE.Vector3(1.25, 0.85, 1.32).normalize(), front: new THREE.Vector3(0, 0, 1),
      top: new THREE.Vector3(0, 1, 1e-6).normalize(), right: new THREE.Vector3(1, 0, 0),
    };
    let view: Exclude<Orientation, "fit"> = "iso";
    let fitted = false;
    function fit(object: THREE.Object3D, direction: THREE.Vector3) {
      const groups = itemHandler.current ? sceneItems(object) : new Map();
      const bounds = groups.size ? itemBounds([...groups.values()].flat()) : new THREE.Box3().setFromObject(object);
      const sphere = bounds.getBoundingSphere(new THREE.Sphere());
      if (sphere.radius <= 0) return;
      const vertical = THREE.MathUtils.degToRad(camera.fov / 2);
      const horizontal = Math.atan(Math.tan(vertical) * camera.aspect);
      const distance = sphere.radius / Math.sin(Math.min(vertical, horizontal)) * 1.15;
      controls.target.copy(sphere.center);
      camera.position.copy(sphere.center).addScaledVector(direction, distance);
      camera.near = Math.max(distance / 1000, 0.000001);
      camera.far = distance * 100;
      camera.updateProjectionMatrix();
      controls.update();
    }
    const draw = (object?: THREE.Object3D) => {
      ground.visible = axes.visible = !displayed.current;
      if (object && !fitted) {
        fitted = true;
        fit(object, directions[view]);
      }
      if (!renderer.getContext().isContextLost()) renderer.render(scene, camera);
      markerValues.current?.forEach((mark, index) => {
        const node = markerLayer.current?.children[index];
        if (!(node instanceof HTMLElement)) return;
        const projected = toScene(mark.position, 1000).project(camera);
        node.hidden = !displayed.current || Math.abs(projected.x) > 1 || Math.abs(projected.y) > 1 || Math.abs(projected.z) > 1;
        node.style.left = `${50 + projected.x * 50}%`;
        node.style.top = `${50 - projected.y * 50}%`;
      });
    };
    viewCommand.current = direction => {
      if (direction !== "fit") view = direction;
      if (!displayed.current) return;
      if (direction === "fit") fit(displayed.current, camera.position.clone().sub(controls.target).normalize());
      else fit(displayed.current, directions[direction]);
      draw();
    };
    controls.addEventListener("change", () => draw());
    const loseContext = (event: Event) => {
      event.preventDefault();
      setError("三维视图连接中断。可重试恢复视图。");
    };
    const restoreContext = () => {
      setError("");
      draw();
    };
    renderer.domElement.addEventListener("webglcontextlost", loseContext);
    renderer.domElement.addEventListener("webglcontextrestored", restoreContext);
    const ray = new THREE.Raycaster();
    const normalMatrix = new THREE.Matrix3();
    function coordinates(event: MouseEvent) {
      const bounds = renderer.domElement.getBoundingClientRect();
      return { bounds, x: event.clientX - bounds.left, y: event.clientY - bounds.top };
    }
    function ndc(x: number, y: number, bounds: DOMRect) {
      return new THREE.Vector2(x * 2 / bounds.width - 1, 1 - y * 2 / bounds.height);
    }
    function rayAt(event: MouseEvent) {
      const { bounds, x, y } = coordinates(event);
      ray.setFromCamera(ndc(x, y, bounds), camera);
      ray.params.Line.threshold = camera.position.distanceTo(controls.target) * 4 / bounds.height;
      return bounds;
    }
    let boxGesture: { pointer: number; x: number; y: number } | null = null;
    let rightPress: { x: number; y: number } | null = null;
    let skipClick = false;
    function handlePick(event: MouseEvent) {
      if (skipClick || dragHandler.current || !displayed.current) return;
      const bounds = rayAt(event);
      if (guideHandler.current && guideLayer.current) {
        const hit = ray.intersectObjects(guideLayer.current.children)[0];
        if (hit) guideHandler.current(hit.object.userData.guideIndex);
        return;
      }
      if (!pickHandler.current) {
        itemHandler.current?.choose(nearestItems(displayed.current, ray).slice(0, 1), event.shiftKey);
        return;
      }
      const object = displayed.current;
      const intersect = () => ray.intersectObject(object, true).find(item => isVisible(item.object) &&
        (item.face || (allowLinePick.current && item.object instanceof THREE.Line)));
      let hit = intersect();
      // A solid GLB may have triangles only. Let a cursor just outside a silhouette
      // reach the visible strip; the CAD kernel still has to resolve the exact edge.
      if (!hit && allowLinePick.current) {
        const {x,y} = coordinates(event);
        const directions = [[1,0],[-1,0],[0,1],[0,-1],[.707,.707],[-.707,.707],[.707,-.707],[-.707,-.707]];
        for (const radius of [1.5,3,5]) {
          const nearby:THREE.Intersection[]=[];
          for (const [dx,dy] of directions) {
            ray.setFromCamera(ndc(x+dx*radius,y+dy*radius,bounds),camera);
            const candidate=intersect();
            if (candidate) nearby.push(candidate);
          }
          if (!nearby.length) continue;
          if (new Set(nearby.map(item=>sceneItemId(item.object))).size===1) hit=nearby.sort((a,b)=>a.distance-b.distance)[0];
          break;
        }
        ray.setFromCamera(ndc(x,y,bounds),camera);
      }
      if (!hit) return;
      const worldNormal = hit.face ? hit.face.normal.clone().applyNormalMatrix(normalMatrix.getNormalMatrix(hit.object.matrixWorld))
        : ray.ray.direction.clone().negate();
      const millimetersPerPixel = (2 * hit.distance * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * 1000) / bounds.height;
      const tolerance = THREE.MathUtils.clamp(6 * millimetersPerPixel, 0.02, 5);
      pickHandler.current({ point: fromScene(hit.point, 1000), normal: fromScene(worldNormal, 1), tolerance, source: sceneItemId(hit.object) });
    }
    function startSelection(event: PointerEvent) {
      setAlternatives(null); setHovered(null);
      if (!itemHandler.current || !displayed.current || dragHandler.current || pickHandler.current) return;
      const { x, y } = coordinates(event);
      if (event.button === 2) rightPress = { x, y };
      if (event.button === 0 && event.pointerType !== "touch") {
        boxGesture = { pointer: event.pointerId, x, y };
        renderer.domElement.setPointerCapture(event.pointerId);
      }
    }
    function moveSelection(event: PointerEvent) {
      if (!boxGesture || event.pointerId !== boxGesture.pointer) return;
      const { x, y } = coordinates(event);
      const width = Math.abs(x - boxGesture.x), height = Math.abs(y - boxGesture.y);
      if (width < 4 && height < 4) { setRegion(null); return; }
      setRegion({ left: Math.min(x, boxGesture.x), top: Math.min(y, boxGesture.y), width, height, crossing: x < boxGesture.x });
    }
    function finishSelection(event: PointerEvent) {
      if (!boxGesture || event.pointerId !== boxGesture.pointer) return;
      const start = boxGesture;
      boxGesture = null; setRegion(null);
      const { bounds, x, y } = coordinates(event);
      if (Math.hypot(x - start.x, y - start.y) < 5 || event.type !== "pointerup" || !displayed.current || !itemHandler.current) return;
      skipClick = true;
      setTimeout(() => { skipClick = false; }, 0);
      rayAt(event);
      itemHandler.current.choose(boxedItems(displayed.current, ndc(start.x, start.y, bounds), ndc(x, y, bounds), ray,
        camera, itemHandler.current.through), event.shiftKey);
    }
    function chooseOther(event: MouseEvent) {
      const { x, y, bounds } = coordinates(event);
      if (!itemHandler.current || !displayed.current || pickHandler.current || dragHandler.current || !rightPress ||
          Math.hypot(x - rightPress.x, y - rightPress.y) > 5) return;
      event.preventDefault();
      rayAt(event);
      const ids = nearestItems(displayed.current, ray);
      if (ids.length > 1) setAlternatives({ x: Math.max(0, Math.min(x, bounds.width - 210)),
        y: Math.max(0, Math.min(y, bounds.height - 130)), ids, additive: event.shiftKey });
    }
    let dragging: { pointer: number; plane: THREE.Plane; start: THREE.Vector3 } | null = null;
    function startDrag(event: PointerEvent) {
      if (!dragHandler.current || !displayed.current || event.button !== 0 || dragging) return;
      const plane = new THREE.Plane().setFromNormalAndCoplanarPoint(camera.getWorldDirection(new THREE.Vector3()),
        toScene(dragHandler.current.origin, 1000));
      rayAt(event);
      const start = ray.ray.intersectPlane(plane, new THREE.Vector3());
      if (!start) return;
      dragging = { pointer: event.pointerId, plane, start };
      controls.enabled = false;
      renderer.domElement.setPointerCapture(event.pointerId);
      event.preventDefault();
      event.stopImmediatePropagation();
    }
    function finishDrag(event: PointerEvent) {
      if (!dragging || dragging.pointer !== event.pointerId) return;
      const { plane, start } = dragging;
      dragging = null;
      controls.enabled = true;
      if (renderer.domElement.hasPointerCapture(event.pointerId)) renderer.domElement.releasePointerCapture(event.pointerId);
      if (event.type !== "pointerup" || !dragHandler.current) return;
      rayAt(event);
      const end = ray.ray.intersectPlane(plane, new THREE.Vector3());
      if (end && end.distanceTo(start) >= 0.00002) dragHandler.current.move(fromScene(end.sub(start), 1000));
    }
    renderer.domElement.addEventListener("click", handlePick);
    renderer.domElement.addEventListener("pointerdown", startSelection);
    renderer.domElement.addEventListener("pointermove", moveSelection);
    renderer.domElement.addEventListener("pointerup", finishSelection);
    renderer.domElement.addEventListener("pointercancel", finishSelection);
    renderer.domElement.addEventListener("lostpointercapture", finishSelection);
    renderer.domElement.addEventListener("contextmenu", chooseOther);
    renderer.domElement.addEventListener("pointerdown", startDrag, true);
    renderer.domElement.addEventListener("pointerup", finishDrag, true);
    renderer.domElement.addEventListener("pointercancel", finishDrag, true);
    renderer.domElement.addEventListener("lostpointercapture", finishDrag, true);
    scene.add(new THREE.HemisphereLight("#ffffff", "#a3aeb3", 2.2));
    const key = new THREE.DirectionalLight("#ffffff", 2.1);
    key.position.set(3, 5, 4);
    scene.add(key);
    const observer = new ResizeObserver(() => {
      const { clientWidth, clientHeight } = target;
      if (clientWidth && clientHeight) {
        renderer.setSize(clientWidth, clientHeight);
        camera.aspect = clientWidth / clientHeight;
        camera.updateProjectionMatrix();
        draw();
      }
    });
    observer.observe(target);
    sceneState.current = { scene, canvas: renderer.domElement, draw };
    return () => {
      sceneState.current = null;
      cameraControls.current = null;
      viewCommand.current = () => {};
      observer.disconnect();
      renderer.domElement.removeEventListener("click", handlePick);
      renderer.domElement.removeEventListener("pointerdown", startSelection);
      renderer.domElement.removeEventListener("pointermove", moveSelection);
      renderer.domElement.removeEventListener("pointerup", finishSelection);
      renderer.domElement.removeEventListener("pointercancel", finishSelection);
      renderer.domElement.removeEventListener("lostpointercapture", finishSelection);
      renderer.domElement.removeEventListener("contextmenu", chooseOther);
      renderer.domElement.removeEventListener("pointerdown", startDrag, true);
      renderer.domElement.removeEventListener("pointerup", finishDrag, true);
      renderer.domElement.removeEventListener("pointercancel", finishDrag, true);
      renderer.domElement.removeEventListener("lostpointercapture", finishDrag, true);
      renderer.domElement.removeEventListener("webglcontextlost", loseContext);
      renderer.domElement.removeEventListener("webglcontextrestored", restoreContext);
      controls.dispose();
      dispose(ground);
      dispose(axes);
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, [label, rendererAttempt]);

  useEffect(() => {
    if (cameraControls.current) {
      cameraControls.current.mouseButtons.LEFT = pick || items || drag ? null : THREE.MOUSE.ROTATE;
    }
  }, [pick, items, drag]);

  useEffect(() => {
    const state = sceneState.current;
    if (!state || (!mesh && !field)) return;
    let released = false;
    let object: THREE.Object3D | undefined;
    setError("");
    state.canvas.setAttribute("aria-busy", "true");
    const show = (loaded: THREE.Object3D) => {
      if (released) {
        dispose(loaded);
        return;
      }
      object = loaded;
      object.traverse(child => {
        if (child instanceof THREE.Points && child.material instanceof THREE.PointsMaterial) {
          child.material.sizeAttenuation = false;
          child.material.size = 3;
        }
      });
      if (twoSided || reflection) object.traverse(child => {
        if (child instanceof THREE.Mesh) {
          const materials = Array.isArray(child.material) ? child.material : [child.material];
          if (reflection) {
            child.material = reflectionMaterial(reflection);
            for (const material of materials) material.dispose();
          } else for (const material of materials) material.side = THREE.DoubleSide;
        }
      });
      displayed.current = object;
      if (itemHandler.current) for (const [id, nodes] of sceneItems(object)) {
        for (const node of nodes) node.visible = !itemHandler.current.hidden.includes(id);
      }
      state.scene.add(object);
      state.draw(object);
      state.canvas.setAttribute("aria-busy", "false");
      if (itemHandler.current) setSceneVersion(version => version + 1);
    };
    if (field) show(fieldMesh(field));
    else if (mesh) new GLTFLoader().parse(mesh, "", loaded => show(loaded.scene), () => {
      if (!released) {
        state.canvas.removeAttribute("aria-busy");
        setError("此修订的三维网格无法读取。");
      }
    });
    return () => {
      released = true;
      state.canvas.removeAttribute("aria-busy");
      if (object) {
        displayed.current = null;
        state.scene.remove(object);
        dispose(object);
        state.draw();
      }
    };
  }, [mesh, twoSided, field, label, rendererAttempt, reflection]);

  useEffect(() => {
    const state = sceneState.current;
    if (!state || !displayed.current || !items) return;
    const outlines: THREE.Box3Helper[] = [];
    const groups = sceneItems(displayed.current);
    for (const [id, nodes] of groups) {
      for (const node of nodes) node.visible = !items.hidden.includes(id);
    }
    for (const [id, nodes] of groups) {
      if (items.selected.includes(id) || hovered === id) {
        const bounds = itemBounds(nodes);
        if (bounds.isEmpty()) continue;
        const outline = new THREE.Box3Helper(bounds, hovered === id ? 0xe18928 : 0x087d91);
        const materials = Array.isArray(outline.material) ? outline.material : [outline.material];
        for (const material of materials) material.depthTest = false;
        outline.renderOrder = 3;
        outlines.push(outline);
        state.scene.add(outline);
      }
    }
    state.draw();
    return () => {
      for (const outline of outlines) { state.scene.remove(outline); outline.dispose(); }
      state.draw();
    };
  }, [items, hovered, sceneVersion, label, rendererAttempt]);

  useEffect(() => {
    const state = sceneState.current;
    if (!state || !selection) return;
    const geometry = new THREE.BufferGeometry();
    const positions = selection.vertices.flatMap(([x, y, z]) => [x / 1000, z / 1000, -y / 1000]);
    geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    let highlight: THREE.Mesh | THREE.Line;
    if ("triangles" in selection) {
      geometry.setIndex(selection.triangles.flat());
      highlight = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial({
        color: "#127f9c", side: THREE.DoubleSide, transparent: true, opacity: 0.34,
        polygonOffset: true, polygonOffsetFactor: -3, polygonOffsetUnits: -3, depthWrite: false,
      }));
    } else {
      highlight = new THREE.Line(geometry, new THREE.LineBasicMaterial({ color: "#007290", depthTest: false }));
    }
    state.scene.add(highlight);
    state.draw();
    return () => {
      state.scene.remove(highlight);
      dispose(highlight);
      state.draw();
    };
  }, [selection, label, rendererAttempt]);

  useEffect(() => {
    const state = sceneState.current;
    if (!state || !datum) return;
    const guide = datumGuide(datum, datumScale);
    state.scene.add(guide);
    state.draw();
    return () => { state.scene.remove(guide); dispose(guide); state.draw(); };
  }, [datum, datumScale, label, rendererAttempt]);

  useEffect(() => {
    const state = sceneState.current;
    if (!state || !guideLines?.length) return;
    const group = new THREE.Group();
    for (const [index,coordinates] of guideLines.entries()) {
      const geometry = new THREE.BufferGeometry().setFromPoints(coordinates.map(point => toScene(point, 1000)));
      const selected = index === highlightedGuide;
      const line = new THREE.Line(geometry,new THREE.LineBasicMaterial({color:selected ? "#e59439" : "#087d91",depthTest:false}));
      line.userData.guideIndex = index;
      line.renderOrder = selected ? 3 : 2;
      group.add(line);
    }
    guideLayer.current = group;
    state.scene.add(group);
    state.draw();
    return () => { guideLayer.current=null; state.scene.remove(group); dispose(group); state.draw(); };
  }, [guideLines, highlightedGuide, label, rendererAttempt]);

  useEffect(() => { sceneState.current?.draw(); }, [marks]);
  useEffect(() => { if (orientation) viewCommand.current(orientation.direction); }, [orientation, sceneVersion]);

  return <div className={pick || pickGuide || drag ? "viewport picking" : "viewport"} ref={viewport}>
    {!!marks?.length && <div className="viewport-marks" ref={markerLayer} aria-hidden="true">
      {marks.map(mark => <span key={mark.id}>{mark.text}</span>)}
    </div>}
    {error ? <div className="viewport-recovery">
      <p role="alert">{error}</p>
      <button type="button" onClick={() => { setError(""); setRendererAttempt(attempt => attempt + 1); }}>重试三维视图</button>
    </div> : !mesh && !field && <p className="viewport-message">{emptyMessage}</p>}
    {(pick || pickGuide) && <p className="viewport-message">{pickHint ?? "点击当前修订中的平面。"}</p>}
    {drag && <p className="viewport-message">{drag.hint}</p>}
    {region && <div className={region.crossing ? "selection-region crossing" : "selection-region"}
      aria-hidden="true" style={{ left: region.left, top: region.top, width: region.width, height: region.height }} />}
    {items && alternatives && <div className="selection-alternatives" role="group" aria-label="选择其他"
      style={{ left: alternatives.x, top: alternatives.y }} onKeyDown={event => {
        if (event.key === "Escape") { setAlternatives(null); setHovered(null); }
      }}>
      <strong>选择其他</strong>
      {alternatives.ids.map(id => <button key={id} type="button" onMouseEnter={() => setHovered(id)}
        onMouseLeave={() => setHovered(null)} onFocus={() => setHovered(id)} onBlur={() => setHovered(null)} onClick={() => {
          items.choose([id], alternatives.additive); setAlternatives(null); setHovered(null);
        }}>{items.names[id] ?? id} <small>{id}</small></button>)}
    </div>}
    {(mesh || field) && <div className="view-directions" role="group" aria-label="视图方向">
      {(Object.entries(orientationLabels) as [Orientation, string][]).map(([direction, name]) =>
        <button type="button" key={direction} onClick={() => viewCommand.current(direction)}>{name}</button>)}
    </div>}
  </div>;
}
