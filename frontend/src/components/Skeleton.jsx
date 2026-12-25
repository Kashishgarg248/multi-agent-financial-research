export const Skeleton = ({ h = 16, w = "100%", r = 8 }) => <div className="skeleton" style={{ height: h, width: w, borderRadius: r }} />;

export function DocGridSkeleton() {
  return (
    <div className="doc-grid" aria-busy="true" aria-label="Loading documents">
      {[0, 1, 2].map((i) => (
        <div className="doc-card skel" key={i}>
          <div className="row-flex"><Skeleton h={40} w={40} r={12} /><div style={{ flex: 1 }}><Skeleton h={14} w="60%" /><div style={{ height: 8 }} /><Skeleton h={11} w="35%" /></div></div>
          <div style={{ height: 16 }} /><Skeleton h={12} w="85%" /><div style={{ height: 14 }} /><Skeleton h={42} />
        </div>
      ))}
    </div>
  );
}
