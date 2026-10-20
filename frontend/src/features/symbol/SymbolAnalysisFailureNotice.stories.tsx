import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { Button } from "@/components/ui/Button";
import { SymbolAnalysisFailureNotice } from "./SymbolAnalysisFailureNotice";

export const Failure = () => (
  <Card className="w-full max-w-3xl">
    <SectionHeader title="个股分析" meta="服务端任务终态" />
    <CardBody className="flex flex-col gap-sp-3">
      <SymbolAnalysisFailureNotice message="风险模型数据不足，分析任务未完成" />
      <div>
        <Button variant="primary" size="sm">重新分析</Button>
      </div>
    </CardBody>
  </Card>
);
