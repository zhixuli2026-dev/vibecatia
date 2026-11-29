export type Feature = {
  id: string;
  kind: string;
  [key: string]: unknown;
};

export type SketchPoint = [number, number];
export type Point3 = [number, number, number];
export type ParameterUnit = "mm" | "cm" | "m" | "inch" | "deg" | "rad" | "scalar";
export type ParameterValue = number | { value: number; unit: ParameterUnit } | { expression: string };
export type BeamAxis = "X" | "Y" | "Z";
export type DesignExperiment = {id: string; name: string; rule_version: string;
  factors: {parameter: string; levels: ParameterValue[]}[]; configurations: string[];
  cantilever: {span_axis: BeamAxis; load_axis: BeamAxis; end_force_n: number; allowable_mpa: number; deflection_limit_mm?: number | null}};
export type ExperimentReport = {rule_version: string; rule_sha256: string; winner: number | null; trials: {
  trial: number; configuration: string | null; levels: Record<string, ParameterValue>;
  mass_kg?: number; bending_stress_mpa?: number; tip_deflection_mm?: number;
  status: "feasible" | "infeasible" | "invalid"; reasons: string[]}[]};
export type FacePick = { point: Point3; normal: Point3; tolerance: number; source?: string };
export type FaceSide = "+X" | "-X" | "+Y" | "-Y" | "+Z" | "-Z";
export type PlanarFaceReference = { source: string } & (
  { side: FaceSide; normal?: never; plane_distance?: never; region_point?: never }
  | { side?: never; normal: Point3; plane_distance?: number; region_point?: Point3 }
);
export type PlaneFrame = { origin: Point3; direction: Point3; x_direction: Point3 };
export type FramePlacement = { translation?: Point3; rotation?: Point3 };
type PublicationLink = FramePlacement & { project_id: string; revision: number; publication: string };
export type LinkedPlane = PublicationLink & { kind: "publication"; frame?: PlaneFrame };
export type LinkedPoint = PublicationLink & { kind: "point_publication"; frame?: { origin: Point3 } };
export type LinkedAxis = PublicationLink & { kind: "axis_publication"; frame?: { origin: Point3; direction: Point3 } };
export type LinkedDatum = LinkedPlane | LinkedPoint | LinkedAxis;
export type FixedPlane = FramePlacement & { kind: "fixed_plane"; frame: PlaneFrame };
export type DatumPlaneReference = { kind: "datum_plane"; source: string; plane?: "XY" | "XZ" | "YZ" };
export type DatumAxisReference = { kind: "datum_axis"; source: string; axis?: "X" | "Y" | "Z" };
export type DatumPointReference = { kind: "datum_point"; source: string };
export type PlaneSupport = PlanarFaceReference | LinkedPlane | FixedPlane | DatumPlaneReference;
export type FaceSelection = { reference: PlanarFaceReference; vertices: Point3[]; triangles: Point3[] };
export type PickedSurface = { source: string; point_mm: Point3; surface: { type: string; face_index: number; normal: Point3; area_mm2: number };
  vertices: Point3[]; triangles: Point3[] };
export type EdgeReference = { source: string } & (
  { adjacent: [PlanarFaceReference, PlanarFaceReference] } | { samples: Point3[] } |
  { rim: { plane: PlanarFaceReference; center: Point3; concentric?: [number,number] } }
);
export type EdgeSelection = { reference: EdgeReference; vertices: Point3[]; point_on_edge?: Point3 };
export type PortConnector = { kind: "pipe"; standard: string; nominal_mm: number } |
  { kind: "electrical"; standard: string; pins: string[] };
export type Publication = { kind: "plane"; reference: PlanarFaceReference } |
  { kind: "point"; position: [Dimension, Dimension, Dimension] } |
  { kind: "axis"; origin: [Dimension, Dimension, Dimension]; direction: "X" | "Y" | "Z"; connector?: PortConnector } |
  { kind: "circular_edge"; component: "point" | "axis"; reference: EdgeReference } |
  { kind: "feature_hole"; component: "point" | "axis"; source: string; center: string } |
  { kind: "datum"; source: string; component?: "XY" | "XZ" | "YZ" | "X" | "Y" | "Z" | "origin" | null };
export type PublishedFrame = { kind: "plane" | "axis" | "point"; origin: Point3; direction?: Point3; x_direction?: Point3; connector?: PortConnector };
export type DatumFrame = Omit<PublishedFrame, "kind"> & { kind: PublishedFrame["kind"] | "system" };
export type Dimension = number | { parameter: string };
export type LayoutPair = [Dimension, Dimension];
export type LayoutAnchor = { source: string; instance: string; hole: string };
export type LayoutDetail = { id: string; holes: {id: string; center: LayoutPair; diameter: Dimension}[]; outline?: LayoutPair[] };
export type LayoutInstance = { id: string; detail: string; origin: LayoutPair; angle?: Dimension };
export type LayoutView = Feature & { kind: "layout_view"; plane?: "XY" | "XZ" | "YZ"; offset?: Dimension;
  support?: PlaneSupport; details: LayoutDetail[]; instances: LayoutInstance[] };
export type LayoutReport = {instances: Record<string, {detail: string; origin: [number,number]; angle_deg: number;
  outline: [number,number][]; holes: Record<string, {uv: [number,number]; position_mm: Point3; diameter_mm: number}>}>};
export type HoleCenter = [Dimension, Dimension] | { id: string; point: [Dimension, Dimension] };
export type PointConstraint =
  | { kind: "fixed"; id: string; point: string; position: [Dimension, Dimension] }
  | { kind: "coordinate_x" | "coordinate_y"; id: string; point: string; value: Dimension; reference?: boolean }
  | { kind: "horizontal" | "vertical" | "coincident"; id: string; points: [string, string] }
  | { kind: "distance" | "delta_x" | "delta_y"; id: string; points: [string, string]; value: Dimension; reference?: boolean };

export type SketchEntity = { id: string; construction?: boolean } & (
  { kind: "line"; points: [string, string] } |
  { kind: "circle"; center: string; radius: number } |
  { kind: "slot"; points: [string, string]; radius: number } |
  { kind: "ellipse"; points: [string, string]; minor_radius: number } |
  { kind: "arc"; center: string; points: [string, string]; clockwise: boolean } |
  { kind: "spline"; points: string[]; closed?: boolean }
);

export type EntityConstraint =
  | { kind: "radius" | "diameter" | "semi_major" | "semi_minor" | "axis_angle"; id: string; entity: string; value: Dimension; reference?: boolean }
  | { kind: "parallel" | "perpendicular" | "equal_length" | "concentric" | "equal_radius" | "tangent";
    id: string; entities: [string, string]; tangent_mode?: "external" | "internal" }
  | { kind: "angle"; id: string; entities: [string, string]; value: Dimension; reference?: boolean }
  | { kind: "point_on"; id: string; point: string; entity: string }
  | { kind: "symmetric"; id: string; points: [string, string]; entity: string };

export type SketchConstraint = PointConstraint | EntityConstraint;
export type SketchOperation = { kind: "trim"; entity: string; tool: string; keep: "start" | "end"; near?: SketchPoint }
  | { kind: "auto_dimension"; entities: string[] }
  | { kind: "offset"; entities: string[]; distance: Dimension }
  | { kind: "mirror"; entities: string[]; axis: string }
  | { kind: "project"; reference: EdgeReference; construction: boolean; entity?: string }
  | { kind: "drag_point"; point: string; position: SketchPoint };

export type ConstrainedSketch = Feature & {
  kind: "constrained_sketch";
  plane: "XY" | "XZ" | "YZ";
  offset: Dimension;
  support?: PlaneSupport;
  points: Record<string, SketchPoint>;
  outline: string[];
  constraints: SketchConstraint[];
  entities?: SketchEntity[];
  projections?: { entity: string; reference: EdgeReference }[];
};

export type SketchSolution = {
  open_points?: string[];
  points: Record<string, SketchPoint>;
  degrees_of_freedom: number;
  status: "fully_constrained" | "underconstrained" | "redundant" | "inconsistent";
  profile: "closed" | "open" | "invalid" | "unsolved";
  conflicts: string[];
  redundant: string[];
  radii?: Record<string, number>;
  curves?: Record<string, SketchPoint[]>;
  reference_dimensions?: Record<string, { value: number; unit: "mm" | "deg" }>;
};

export type GeometryMeasurement = { kind: "distance" | "angle" | "length" | "radius" | "diameter" | "area" | "thickness" | "hole_clearance" | "curvature_comb";
  value: number; unit: "mm" | "mm2" | "deg" | "per_mm"; segments: Point3[][] };

export type DesignCheck = { id: string; left: string; relation: "lt" | "le" | "eq" | "ge" | "gt"; right: string;
  severity: "warning" | "error" };
export type PartMaterial = { name: string; density_kg_m3: number; young_modulus_mpa?: number | null; poisson_ratio?: number | null };
export type FeatureTemplate = { name: string; outputs: string[]; parameters: Record<string, string>; planes: Record<string, string> };
export type TemplateInstance = { template_project_id: string; template_revision: number; template: string; prefix: string;
  parameters: Record<string, Exclude<ParameterValue, { expression: string }> | { parameter: string }>;
  planes: Record<string, PlaneSupport> };

export type ManufacturingMark = { id: string } & ({ kind: "diameter"; reference: EdgeReference } |
  { kind: "datum"; reference: PlanarFaceReference | EdgeReference; letter: string } |
  { kind: "cylindricity"; reference: EdgeReference; value_mm: number } |
  { kind: "circular_runout" | "total_runout"; reference: EdgeReference; value_mm: number; datums: string[] } |
  { kind: "flatness" | "surface_profile"; reference: PlanarFaceReference; value_mm: number } |
  { kind: "parallelism" | "perpendicularity"; reference: PlanarFaceReference; value_mm: number; datums: string[] } |
  { kind: "position"; reference: EdgeReference; value_mm: number; datums: string[]; material?: "MMC" | "LMC" });
export type MeasuredMark = { id: string; kind: ManufacturingMark["kind"]; source: string; value_mm: number | null; position_mm: Point3;
  letter?: string; datums?: { id: string; letter: string }[]; material?: "MMC" | "LMC" | null };
type DrapePeak = { value: number; point_mm: Point3; uv?: [number, number] };
export type LaminateReport = { support: string; ply_count: number; mass_kg: number;
  placement?:PlyPlacementReport;
  drape?: { status: "exceeds_limits" | "within_limits"; failed: { zone: string; ply: string }[];
    maximum_shear_deg: number; maximum_strain_percent: number; method?: "orthotropic_energy"; guide?: string };
  zones: { id: string; thickness_mm: number; plies: { id: string; material: string; angle_deg: number; thickness_mm: number;
    width_mm: number; height_mm: number; mass_kg: number; role?: "ply" | "cut" | "lap";
    drape?: { within_limits: boolean; maximum_shear: DrapePeak; maximum_yarn_strain: DrapePeak; maximum_fiber_deviation: DrapePeak;
      maximum_slip?: DrapePeak; wrinkle_amplitude?: DrapePeak } }[];
    drops?: { axis: string; station: number; span: [number, number]; point_mm: Point3; ply_count_change: number;
      thickness_step_mm: number; spacing_mm: number | null; within_limits: boolean }[] }[];
  overlaps?: { id: string; zones: [string, string]; minimum_width_mm: number; maximum_width_mm: number; continuous_solid: boolean }[];
  transitions: { zones: [string, string]; ply_count_change: number; angle_step_deg: number; thickness_step_mm: number;
    material_changes: number; point_mm: Point3; within_limits: boolean }[] };
type MoldStageStatus = "blocked" | "interference" | "sampled_clear" | "continuous_clear" | "indeterminate";
type MoldTravel = { component: string; from_mm: number; to_mm: number };
type MoldStage = MoldTravel & { status: MoldStageStatus; co_moves?: MoldTravel[];
  blocking?: { component: string; minimum_mm: number; actual_mm: number }[];
  worst?: { moving: string; obstacle: string; overlap_mm3: number; point_mm: Point3; travel_mm: number };
  continuous?: { status: "interference" | "indeterminate" | "continuous_clear"; pairs_checked: number;
    intervals: { moving: string; obstacle: string; progress: [number, number]; status: "interference" | "indeterminate";
      witness?: { progress: number; overlap_mm3: number; point_mm: Point3 } }[] } };
export type MoldEquipmentReport = {series:string; stock_bounds_mm:[Point3,Point3]; status:"clear"|"conflict";
  opening_mm:number; ejection_stroke_mm:number; min_opened_cavity_gap_mm:number;
  issues:{first:string;second:string;reason:string;world_point_mm?:Point3;gap_mm?:number;overlap_mm3?:number}[];
  ejectors:Record<string,{tip_mm:Point3;wall_mm:number;diameter_mm:number;opened_cavity:{gap_mm:number}}>;
  circuits:Record<string,{half:"core"|"cavity"; connected:boolean; length_mm:number;diameter_mm:number;ports_mm:Point3[];
    pin_checks:{first:string;axis_distance_mm:number;gap_mm:number;steel_web_mm:number}[]}>;
  feed?:{connected:boolean;inlet_mm:Point3;gate_mm:Point3}|null;
  bom:{id:string;quantity:number;size_mm:Point3;volume_mm3:number}[]};
export type MoldReport = { axis: string; parting_loops: number; parting_length_mm: number; parting_area_mm2: number; parting_point_mm: Point3;
  equipment?:MoldEquipmentReport;
  parting_surface?: string; parting_faces?: number;
  core_volume_mm3: number; cavity_volume_mm3: number; minimum_sampled_draft_deg: number | null; maximum_overlap_mm3: number;
  opening_direction?: Point3;
  opening_program?: { status: MoldStageStatus; positions_mm: Record<string, number>; stages: MoldStage[] };
  draft_risks: { face: number; half: "core" | "cavity"; angle_deg: number; point_mm: Point3 }[];
  opening_samples: { travel_mm: number; core_overlap_mm3: number; cavity_overlap_mm3: number;
    core_insert_overlap_mm3?: number; cavity_insert_overlap_mm3?: number }[];
  side_pulls?: { id: string; side: string; direction?: Point3; stroke_mm: number; volume_mm3: number; point_mm: Point3; maximum_overlap_mm3: number;
    samples: { travel_mm: number; product_overlap_mm3: number; tooling_overlap_mm3: number }[] }[] };
export type MachiningBox = { origin: Point3; size: Point3 };
export type MachiningTool = { number: number; diameter_mm: number; gauge_mm: number; holder_diameter_mm: number; holder_length_mm: number;
  tip?: "flat" | "ball"; length_compensation_mm?: number };
type MachiningOperationSettings = { id: string; tool: number; bottom_mm: number; feed_mm_min: number; spindle_rpm: number };
export type DrillOperation = MachiningOperationSettings & { centers: [number, number][] };
export type MillingOperation = MachiningOperationSettings & { kind: "mill"; path: [number, number][]; step_down_mm: number; plunge_mm_min: number };
export type PocketMilling = Omit<MachiningOperationSettings, "bottom_mm"> & { kind: "pocket_mill"; floor: PlanarFaceReference;
  step_down_mm: number; step_over_mm: number; wall_allowance_mm: number; plunge_mm_min: number; finish_feed_mm_min: number };
export type MachiningOperation = DrillOperation | MillingOperation | PocketMilling;
export type SurfacePocket = Omit<MachiningOperationSettings, "bottom_mm"> & { kind: "surface_pocket"; support_point: Point3;
  step_down_mm: number; step_over_mm: number; finishing_clearance_mm: number; roughing_allowance_mm: number;
  finish_feed_mm_min: number; plunge_mm_min: number };
export type MachinePose = { point_mm: Point3; a_deg: number; c_deg: number; cutting: boolean };
export type MultiAxisPath = Omit<MachiningOperationSettings, "bottom_mm"> & { kind: "axis_path"; poses: MachinePose[] };
export type FiveAxisSetup = { linear_joint_limits: MachiningBox; a_limits_deg: [number, number]; c_limits_deg: [number, number];
  simulation_grid_mm: number; rotary_feed_deg_min: number; pivot_mm: Point3; g54_machine_mm: Point3; rotary_offsets_mm: [number, number] };
export type MachiningPlan = { id: string; target: string; stock: MachiningBox; fixtures?: MachiningBox[];
  work_origin: Point3; travel_wcs?: MachiningBox; safe_z_mm: number; tools: MachiningTool[];
  operations: (MachiningOperation | SurfacePocket | MultiAxisPath)[]; machine?: FiveAxisSetup; volume_tolerance_mm3: number };
export type TurningPass = {id:string; kind:"outside"|"groove"|"partoff"; tool:number; start_mm:number; end_mm:number;
  diameter_mm:number; radial_step_mm?:number; feed_mm_min:number; spindle_rpm:number};
export type TurretTrack = {id:string;envelope_radius_mm:number;poses:{time_s:number;center_mm:Point3}[]};
export type TurningPlan = {kind:"lathe";id:string;target:string;work_origin:Point3;stock_diameter_mm:number;
  stock_length_mm:number;stickout_mm:number;chuck_outer_diameter_mm:number;approach_mm?:number;
  tools:{number:number;width_mm:number;projection_mm:number;holder_width_mm:number}[];operations:TurningPass[];turrets?:TurretTrack[]};
export type MachiningReport = { postprocessor: string; verified: boolean; residual_mm3?: number; overcut_mm3?: number;
  turning?:{sections:{start_mm:number;end_mm:number;diameter_mm:number}[];chuck_gap_mm:number;cut_length_mm:number;
    turrets:{turrets:string[];gap_mm:number;time_s:number;centers_mm:Point3[]}|null;
    passes:{operation:string;kind:TurningPass["kind"];tool:number;moves:{code:"G0"|"G1";xz_mm:[number,number]}[]}[]};
  removed_mm3?: number; simulation?: { grid_cell_mm: Point3; residual_mm3: number; overcut_mm3: number; removed_mm3: number }[];
  machine?: { segments_checked: number; certified_joint_ranges: Record<string, [number, number]>; holder_clearance_mm: number | null };
  issues: { description: string; operation?: string; point_mm: Point3 | null; code?: string; axis?: string }[];
  work_origin_mm?: Point3; safe_z_mm?: number; operations?: ({ operation: string } & (
    { positions_mm: Point3[] } | { kind: "mill"; path_mm: [number, number][]; depths_mm: number[]; phase?: "rough" | "finish" }
    | { kind: "xyzac"; start: MachinePose; poses: MachinePose[]; phase: "rough" | "finish" | "multi_axis"; support_area_mm2?: number }
  ))[] };

export type GeometrySet = {id:string;name:string;kind:"geometrical"|"ordered";parent:string|null;members:string[]};
export type Document = {
  geometry_sets?: GeometrySet[];
  parameters: Record<string, ParameterValue>;
  features: Feature[];
  outputs: string[];
  suppressed?: string[];
  publications?: Record<string, Publication>;
  configurations?: Record<string, Record<string, ParameterValue>>;
  active_configuration?: string | null;
  design_checks?: DesignCheck[];
  material?: PartMaterial | null;
  templates?: Record<string, FeatureTemplate>;
  manufacturing_marks?: ManufacturingMark[];
  machining_plans?: (MachiningPlan | TurningPlan)[];
  experiments?: DesignExperiment[];
};

export type Project = { id: string; name: string; current_revision: number; is_template?: boolean;
  parent_project_id?: string | null; role?: "owner" | "editor" | "viewer" };

export type PlyPlacementReport = {registration:{tool:string;rotation:Point3[];translation_mm:Point3;
  max_residual_mm:number;tolerance_mm:number;targets:{id:string;nominal_mm:Point3;measured_mm:Point3;residual_mm:number}[]};
  pieces:{zone:string;id:string;source_ply:string;sequence:number;material:string;angle_deg:number;thickness_mm:number;
    piece_sha256:string;outline_mm:Point3[];warp:Point3;anchor_mm:Point3}[]};

export type Measurements = {
  layouts?: Record<string, LayoutReport>;
  experiments?: Record<string, ExperimentReport>;
  geometric_checks?: GeometryMeasurement[];
  unit: string;
  size: [number, number, number];
  minimum?: Point3;
  solid_count: number;
  volume: number;
  sketches?: Record<string, SketchSolution>;
  parameter_values?: Record<string, { value: number; unit: string }>;
  sheet_metal?: Record<string, FlatPattern>;
  recognized_sheets?: Record<string, RecognizedSheetReport>;
  point_clouds?: Record<string, { count: number }>;
  subdivision_cages?: Record<string, {cage_vertices:number; cage_quads:number; refined_quads:number;
    surface_patches:number; crease_edges:number; symmetry_gap_mm:number; smooth_angle_deg:number;
    crease_angle_range_deg:[number,number] | null; cage_lines:Point3[][]}>;
  scan_surfaces?: Record<string, ScanSurfaceReport>;
  scan_patches?: Record<string, ScanPatchReport>;
  developed_faces?: Record<string, TrimmedPattern>;
  coupled_blends?: Record<string,{periodic?:boolean;seam_offsets_mm?:[number,number];gaussian_bound_per_mm2?:number;flat_pattern?:DevelopedPattern;patch_ranges?:[number,number][];stations:Array<({
    first_ratio:number; second_ratio:number; end_derivatives_mm:[number,number]
  } | {spine_ratio:number; spine_point_mm:Point3; normal:Point3; plane_error_mm:number}) & {section_mm:Point3[]}>}>;
  branched_cages?: Record<string,{cage_vertices:number; cage_quads:number; control_edges:[number,number][];
    cage_lines:Point3[][]; extraordinary_vertices:Record<string,number>; max_seam_gap_mm:number;
    max_smooth_angle_deg:number; crease_angle_deg:Record<string,number>; samples_per_seam:number;
    interfaces:Record<string,{area_mm2:number;center_mm:Point3}>}>;
  surface_area?: number;
  frozen_boundary_repairs?: Record<string, {face_count:number; displacement_bound_mm:number; seam_gap_mm:number; frozen_deviation_mm:number}>;
  short_edge_repairs?: Record<string, {threshold_mm:number; original_edges:number; result_edges:number; original_short_edges:number; remaining_short_edges:number; protected_edges:number}>;
  panel_retention?: Record<string, { maximum_deviation_mm: number; maximum_at: Point3; rms_deviation_mm: number; sample_count: number }>;
  region_deformations?: Record<string, { maximum_upper_bound_mm: number; maximum_at?: Point3 | null; face_count: number;
    inner_loops: number; shared_edges: number; continuity?: "preserve" | "g2" | "g3"; periodic_pole?: [number, number];
    periodic_seams?: Record<string, { position_gap_mm: number; derivative_gaps: number[] }> }>;
  curve_length?: number;
  publications?: Record<string, PublishedFrame>;
  center_of_volume_mm?: Point3;
  active_configuration?: string | null;
  design_checks?: { id: string; passed: boolean; severity: DesignCheck["severity"];
    left: { value: number; unit: string }; right: { value: number; unit: string } }[];
  mass_properties?: { material: string; density_kg_m3: number; mass_kg: number; center_mm: Point3 };
  datums?: Record<string, DatumFrame>;
  manufacturing_marks?: MeasuredMark[];
  laminates?: Record<string, LaminateReport>;
  molds?: Record<string, MoldReport>;
  structural_frames?: Record<string, { material: string; total_cut_length_mm: number;
    members: { mark: string; quantity: number; cut_length_mm: number; end_angles_deg: [number, number] }[];
    welds: { id: string; leg_mm: number; length_mm: number; members: string[] }[] }>;
  machining?: Record<string, MachiningReport>;
};

export type ScanSurfaceReport = { radius_mm: number; axis: Point3; origin_mm: Point3; angle_deg: number;
  within_tolerance: boolean; fit_count: number; holdout_count: number; rms_mm: number; maximum_mm: number; raw_maximum_mm: number;
  worst: { source: string; point_number: number; position_mm: Point3; signed_mm: number }[];
  scans: { source: string; count: number; region_excluded: number; isolated: number; registration_rms_mm: number }[] };
export type ScanPatchReport = Pick<ScanSurfaceReport, "within_tolerance" | "fit_count" | "rms_mm" | "maximum_mm" | "worst"> & {
  control_counts: [number, number]; check_count: number; fit_rms_height_mm: number;
  scans: { source: string; count: number; used: number; excluded: number; outside: number }[];
  check_scans: { source: string; count: number; checked: number; outside: number; maximum_mm: number }[];
};
export type RecognizedSheetReport = { width_mm: number; thickness_mm: number; difference_mm3: number;
  panels: { id: string; length: number; bend?: { angle: number; radius: number } }[]; open_bends: string[] };
export type FlatPattern = {
  length: number; width: number; thickness: number; k_factor?: number;
  circular_flange?: {side:"inner"|"outer"; stock_method:"constant_thickness_volume";stock_radius_mm:number;blank_area_mm2:number;
    edge_circumference_change:number;tip_mm:Point3};
  inner_contour_bulges?: number[][];
  outline_bulges?: number[];
  hopper?: {start_radius_mm:number;end_radius_mm:number;height_mm:number;slant_mm:number;blank_area_mm2:number;
    sector_inner_radius_mm:number;sector_outer_radius_mm:number;sector_angle_deg:number;seam_line_mm:[Point3,Point3]};
  inner_contours?: SketchPoint[][];
  roll?: {blank_area_mm2?:number;windows?:{id:string; start_deg:number;sweep_deg:number;axial_start_mm:number;axial_end_mm:number}[];
    inner_radius_mm:number;outer_radius_mm:number;neutral_radius_mm:number;sweep_deg:number;seam_deg:number;closed:boolean;
    unfolded:boolean;center_mm:Point3;axis:Point3;seam_line_mm:[Point3,Point3];flat_direction:Point3};
  allowance_method?: "table";
  outline?: [number, number][];
  bends: { id: string; x: number; angle: number; radius: number; allowance: number; direction: "up" | "down";
    allowance_row?: string; opened?: boolean; start_y?: number; end_y?: number; points?: [SketchPoint, SketchPoint];
    forming?: { strain_direction: string; outer_strain: number; strain_limit: number; crack_risk: boolean;
      springback_deg: number; released_angle_deg: number } }[];
  holes: { id: string; panel: string; x: number; y: number; diameter: number }[];
  cutouts?: { id: string; kind: "rectangle" | "slot"; x: number; y: number; length: number; width: number;
    direction: "along" | "across" }[];
  forming_marks?: { id: string; x: number; y: number; radius: number; radius_y?: number; height: number;
    thickness_samples?: { count: number; minimum_mm: number; maximum_mm: number; minimum_at_mm: Point3 } }[];
  corner_joints?: { id: string; corner: string; clearance_mm: number; required_mm: number; within_limit: boolean }[];
  forming_material?: { name: string; rolling_direction: "X" | "Y" };
};

export type DevelopedPattern = Pick<FlatPattern, "length" | "width" | "bends" | "holes"> & {
  outline: SketchPoint[]; rulings: [SketchPoint, SketchPoint][];
  surface_area_mm2: number; cut_area_mm2: number; tolerance_mm: number;
  max_rail_error_mm: number; max_chord_sample_error_mm: number; max_chord_bound_mm: number;
  rail_lengths_mm: [number, number]; cut_rail_lengths_mm: [number, number];
};

export type TrimmedPattern = Pick<DevelopedPattern, "length" | "width" | "bends" | "holes" | "outline" | "rulings" |
  "surface_area_mm2" | "cut_area_mm2" | "tolerance_mm" | "max_chord_bound_mm"> & {
  inner_contours: SketchPoint[][]; seam_point_mm?: Point3; source_inner_loops?: number; contour_lengths_mm: number[]; cut_contour_lengths_mm: number[]; max_contour_error_mm: number;
};

export function developedPatterns(measured?: Partial<Measurements> | null): Record<string, DevelopedPattern | TrimmedPattern> {
  const profiles: Record<string, DevelopedPattern | TrimmedPattern> = { ...measured?.developed_faces };
  for (const [id, report] of Object.entries(measured?.coupled_blends ?? {})) {
    if (report.flat_pattern) profiles[id] = report.flat_pattern;
  }
  return profiles;
}

export type RevisionSummary = {
  revision: number;
  base_revision: number;
  agent_proposal_id: string | null;
  undo_revision: number | null;
  redo_revision: number | null;
  navigation_action: "undo" | "redo" | null;
  measurements: Measurements;
};

export type Revision = RevisionSummary & { document: Document };

export type ExportFormat = "step" | "iges" | "stl" | "glb";
export type SourceFormat = "step" | "iges" | "dxf" | "xyz";
export type GeometrySource = { id: string; name: string; measurements: Measurements };

export type ExportJob = {
  id: string;
  revision: number;
  format: ExportFormat;
  document_id?: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  error: string | null;
};

export type AgentProposal = {
  id: string;
  base_revision: number;
  prompt: string;
  selected_feature: string | null;
  plan: {
    action: "change" | "inspect" | "clarify" | "compare";
    message: string;
    selected_face?: PlanarFaceReference;
    selected_edge?: EdgeReference;
    commands: { kind: string; name?: string; id?: string; feature?: Feature; outputs?: string[] }[];
    alternatives?: { id: string; label: string; measurements: Pick<Measurements, "size" | "solid_count" | "volume" | "geometric_checks"> }[];
    variant_of?: string;
  };
  document: Document | null;
  measurements: Measurements | null;
};

export class CadRequestError extends Error {
  constructor(message: string, readonly guideLines: Point3[][]) { super(message); }
}

export class StaleRevisionError extends Error {}
export class ComposerConflictError extends Error {}

export class Api {
  constructor(private readonly token: string) {}

  async request(path: string, init: RequestInit = {}) {
    const headers = new Headers(init.headers);
    headers.set("Authorization", "Bearer " + this.token);
    if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    const response = await fetch("/api" + path, { ...init, headers });
    if (!response.ok) {
      const { detail } = await response.json().catch(() => ({}));
      if (detail?.code === "composer_conflict") throw new ComposerConflictError(detail.message);
      if (detail?.code === "stale_revision") {
        if (detail.message) throw new StaleRevisionError(detail.message);
        if (detail.document_name) {
          throw new StaleRevisionError(detail.document_name + "已更新到修订 " + detail.current_revision + "。请基于最新版本重新规划。");
        }
        throw new StaleRevisionError("服务器已更新到修订 " + detail.current_revision + "。请重新打开项目。");
      }
      if (detail?.feature) throw new CadRequestError(detail.feature + " · " + detail.message,
        Array.isArray(detail.guide_lines) ? detail.guide_lines : []);
      if (typeof detail === "string") throw new Error(detail);
      if (Array.isArray(detail)) throw new Error(detail.map((item) => item.msg).join("。"));
      throw new Error(detail?.message ?? "请求失败（" + response.status + "）");
    }
    return response;
  }

  async json<T>(path: string, value?: unknown): Promise<T> {
    const response = await this.request(path, value === undefined ? {} : {
      method: "POST", body: JSON.stringify(value),
    });
    return response.json();
  }

  async mesh(path: string, candidate?: unknown): Promise<ArrayBuffer> {
    const response = await this.request(path, candidate === undefined ? {} : {
      method: "POST", body: JSON.stringify(candidate),
    });
    return response.arrayBuffer();
  }

  async importSource(path: string, file: File): Promise<GeometrySource> {
    return this.upload<GeometrySource>(path + "?" + new URLSearchParams({ filename: file.name }), file);
  }

  async upload<T>(path: string, file: File): Promise<T> {
    const response = await this.request(path, {
      method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" },
    });
    return response.json();
  }

  async download(path: string, name: string): Promise<void> {
    const response = await this.request(path);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
