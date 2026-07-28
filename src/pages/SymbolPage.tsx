import { useParams } from "react-router-dom";
import { SymbolHeader } from "@/features/symbol/SymbolHeader";
import { SymbolChart } from "@/features/symbol/SymbolChart";
import { SymbolVerdict } from "@/features/symbol/SymbolVerdict";
import { EvidenceTabs } from "@/features/symbol/EvidenceTabs";
import { SymbolRail } from "@/features/symbol/SymbolRail";
import { SymbolLanding } from "@/features/symbol/SymbolLanding";

/** 个股 `/s/:code`(PAGESPEC §2 `.dc 2185–2554`):Z1 头 / Z2 图 / Z3 研判 / Z4 证据 + 右栏。无 code → 着陆页(FE-FIX-001)。 */
export default function SymbolPage() {
  const { code } = useParams();

  if (!code) {
    return <SymbolLanding />;
  }

  return (
    <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[minmax(0,1fr)_320px]">
      <div className="flex min-w-0 flex-col gap-sp-3">
        <SymbolHeader code={code} />
        <SymbolChart code={code} />
        <SymbolVerdict code={code} />
        <EvidenceTabs code={code} />
      </div>
      <aside className="lg:sticky lg:top-[68px] lg:self-start">
        <SymbolRail code={code} />
      </aside>
    </div>
  );
}
