import { createRequire } from 'node:module';
import { join } from 'node:path';

// The SST platform includes its own implementation as raw TypeScript. Type
// check all of our files against its API with the monorepo's strict settings.
const root = import.meta.dirname;
const requireFromPlatform = createRequire(
  join(root, '.sst/platform/package.json'),
);
const ts = requireFromPlatform('typescript');
const config = ts.getParsedCommandLineOfConfigFile(
  join(root, 'tsconfig.json'),
  {},
  {
    ...ts.sys,
    onUnRecoverableConfigFileDiagnostic: (diagnostic) => {
      throw new Error(String(diagnostic.messageText));
    },
  },
);
const program = ts.createProgram(config.fileNames, config.options);
const errors = [
  ...config.errors,
  ...program.getGlobalDiagnostics(),
  ...program.getOptionsDiagnostics(),
];
for (const file of config.fileNames) {
  const source = program.getSourceFile(file);
  if (!source) throw new Error(`Missing source: ${file}`);
  errors.push(
    ...program.getSyntacticDiagnostics(source),
    ...program.getSemanticDiagnostics(source),
  );
}
if (errors.length) {
  process.stderr.write(
    ts.formatDiagnostics(errors, {
      getCanonicalFileName: (name) => name,
      getCurrentDirectory: () => root,
      getNewLine: () => '\n',
    }),
  );
  process.exitCode = 1;
}
