import type { DevelopedPattern, FlatPattern, TrimmedPattern } from "./api";

const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 5 });

type DisplayProfile = Omit<FlatPattern, "thickness" | "k_factor"> & Partial<Pick<DevelopedPattern, "rulings"> & Pick<TrimmedPattern, "inner_contours">>;

export function FlatPatternView({ profile }: { profile: DisplayProfile }) {
  const span = Math.max(profile.length, profile.width);
  const margin = span * 0.05;
  const pathData=(boundary:[number,number][],bulges:number[])=>boundary.reduce((path,p,i)=>{
    const q=boundary[(i+1)%boundary.length], b=bulges[i];
    if(!b) return path+` L ${q[0]} ${profile.width-q[1]}`;
    const r=Math.hypot(q[0]-p[0],q[1]-p[1])*(1+b*b)/(4*Math.abs(b));
    return path+` A ${r} ${r} 0 ${Math.abs(b)>1?1:0} ${b>0?0:1} ${q[0]} ${profile.width-q[1]}`;
  },`M ${boundary[0][0]} ${profile.width-boundary[0][1]}`)+" Z";
  const curvedPath=profile.outline && profile.outline_bulges && pathData(profile.outline,profile.outline_bulges);
  return <div className="drawing-canvas">
    <svg className="drawing-paper" role="img" aria-label={profile.rulings ? "可展板展开图" : "钣金展开图"}
      viewBox={`${-margin} ${-margin} ${profile.length + 2 * margin} ${profile.width + 2 * margin}`}>
      {curvedPath ? <path aria-label="圆弧切割轮廓" className="drawing-line VISIBLE" d={curvedPath}/> :
        profile.outline ? <polygon className="drawing-line VISIBLE"
        points={profile.outline.map(([x, y]) => `${x},${profile.width - y}`).join(" ")} /> :
        <rect width={profile.length} height={profile.width} className="drawing-line VISIBLE" />}
      {profile.inner_contours?.map((loop, i) => profile.inner_contour_bulges?.[i] ?
        <path key={i} aria-label={`内轮廓 ${i+1}`} className="drawing-line VISIBLE" d={pathData(loop,profile.inner_contour_bulges[i])}/> : <polygon key={i} aria-label={`内轮廓 ${i + 1}`} className="drawing-line VISIBLE"
        points={loop.map(([x, y]) => `${x},${profile.width - y}`).join(" ")} />)}
      {profile.rulings?.map(([[x1, y1], [x2, y2]], i) =>
        <line key={i} className="drawing-line RULINGS" x1={x1} x2={x2} y1={profile.width - y1} y2={profile.width - y2} />)}
      {profile.bends.map(bend => {
        const [[x1, y1], [x2, y2]] = bend.points ?? [[bend.x, bend.end_y ?? profile.width], [bend.x, bend.start_y ?? 0]];
        return <line key={bend.id} className={`drawing-line ${bend.direction === "up" ? "BEND_UP" : "BEND_DOWN"}`}
          x1={x1} x2={x2} y1={profile.width - y1} y2={profile.width - y2} />;
      })}
      {profile.holes.map(hole => <circle key={hole.id} className="drawing-line VISIBLE"
        cx={hole.x} cy={profile.width - hole.y} r={hole.diameter / 2} />)}
      {profile.forming_marks?.map(mark => {
        const className = `drawing-line ${mark.height > 0 ? "FORM_UP" : "FORM_DOWN"}`;
        return mark.radius_y ? <ellipse key={mark.id} className={className} cx={mark.x} cy={profile.width - mark.y} rx={mark.radius} ry={mark.radius_y} />
          : <circle key={mark.id} className={className} cx={mark.x} cy={profile.width - mark.y} r={mark.radius} />;
      })}
      {profile.cutouts?.map(cut => <rect key={cut.id} className="drawing-line VISIBLE" width={cut.length} height={cut.width}
        x={cut.x - cut.length / 2} y={profile.width - cut.y - cut.width / 2} rx={cut.kind === "slot" ? cut.width / 2 : 0}
        transform={cut.direction === "across" ? `rotate(90 ${cut.x} ${profile.width - cut.y})` : undefined} />)}
    </svg>
    {(profile.forming_material || profile.corner_joints?.length || profile.forming_marks?.some(mark => mark.thickness_samples)) && <div role="status">
      {profile.forming_material && <p>{profile.forming_material.name} · 轧制方向 {profile.forming_material.rolling_direction}</p>}
      <ul>
        {profile.corner_joints?.map(item => <li key={item.id}>{item.id} · 实测间隙 {number.format(item.clearance_mm)} mm ·
          {item.within_limit ? "满足间隙要求" : "低于最小间隙"}</li>)}
        {profile.bends.map(item => item.forming && <li key={item.id}>{item.id} · 外纤维应变 {number.format(item.forming.outer_strain * 100)}% ·
          回弹 {number.format(item.forming.springback_deg)}° · {item.forming.crack_risk ? "开裂风险" : "符合应变限值"}</li>)}
        {profile.forming_marks?.map(mark => mark.thickness_samples && <li key={mark.id}>{mark.id} ·
          采样厚度 {number.format(mark.thickness_samples.minimum_mm)} 到 {number.format(mark.thickness_samples.maximum_mm)} mm</li>)}
      </ul>
    </div>}
  </div>;
}
