import * as ts from "typescript";

export type DirectTransportKind = "fetch" | "XMLHttpRequest" | "axios";

const AXIOS_METHODS = new Set(["request", "get", "post", "put", "patch", "delete", "head", "options"]);

function axiosBindings(sourceFile: ts.SourceFile) {
  const objects = new Set(["axios"]);
  const functions = new Set<string>();
  for (const statement of sourceFile.statements) {
    if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier)
      || statement.moduleSpecifier.text !== "axios") continue;
    const clause = statement.importClause;
    if (clause?.name) objects.add(clause.name.text);
    if (clause?.namedBindings && ts.isNamespaceImport(clause.namedBindings)) objects.add(clause.namedBindings.name.text);
    if (clause?.namedBindings && ts.isNamedImports(clause.namedBindings)) {
      for (const item of clause.namedBindings.elements) {
        const imported = item.propertyName?.text ?? item.name.text;
        if (AXIOS_METHODS.has(imported)) functions.add(item.name.text);
      }
    }
  }
  const instances = new Set<string>();
  const visit = (node: ts.Node) => {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer
      && ts.isCallExpression(node.initializer)) {
      const member = staticMember(node.initializer.expression);
      if (member?.name === "create" && ts.isIdentifier(member.owner) && objects.has(member.owner.text))
        instances.add(node.name.text);
    }
    ts.forEachChild(node, visit);
  };
  visit(sourceFile);
  return { functions, instances, objects };
}

function isGlobalObject(node: ts.Expression): boolean {
  return ts.isIdentifier(node) && ["window", "globalThis", "self"].includes(node.text);
}

function staticMember(node: ts.Expression): { owner: ts.Expression; name: string } | undefined {
  if (ts.isPropertyAccessExpression(node)) return { owner: node.expression, name: node.name.text };
  if (ts.isElementAccessExpression(node)
    && node.argumentExpression
    && (ts.isStringLiteral(node.argumentExpression) || ts.isNoSubstitutionTemplateLiteral(node.argumentExpression)))
    return { owner: node.expression, name: node.argumentExpression.text };
  return undefined;
}

export function createTransportDetector(sourceFile: ts.SourceFile) {
  const axios = axiosBindings(sourceFile);
  return (node: ts.Node): DirectTransportKind | undefined => {
    if (ts.isCallExpression(node)) {
      if (ts.isIdentifier(node.expression) && node.expression.text === "fetch") return "fetch";
      const member = staticMember(node.expression);
      if (member?.name === "fetch" && isGlobalObject(member.owner)) return "fetch";
      if (member && member.name !== "create" && ts.isIdentifier(member.owner)
        && (axios.objects.has(member.owner.text) || axios.instances.has(member.owner.text))) return "axios";
      if (ts.isIdentifier(node.expression)
        && (axios.objects.has(node.expression.text) || axios.functions.has(node.expression.text))) return "axios";
    }
    if (ts.isNewExpression(node)) {
      if (ts.isIdentifier(node.expression) && node.expression.text === "XMLHttpRequest") return "XMLHttpRequest";
      const member = staticMember(node.expression);
      if (member?.name === "XMLHttpRequest" && isGlobalObject(member.owner)) return "XMLHttpRequest";
    }
    return undefined;
  };
}
