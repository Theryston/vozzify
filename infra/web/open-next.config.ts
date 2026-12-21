export default {
  buildCommand: 'nub --no-env-file run build',
  // Function URL streaming is unsupported inside the VPC. Audio bypasses SSR.
  default: { override: { wrapper: 'aws-lambda' } },
  // OpenNext's installer invokes npm. build.sh installs Sharp for Lambda via nub.
  imageOptimization: { install: false },
};
