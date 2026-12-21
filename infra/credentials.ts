export function parameter(id: string, value: $util.Input<string>) {
  return new aws.ssm.Parameter(
    id,
    {
      name: `/vozzify/production/${id}`,
      type: 'SecureString',
      value: $util.secret(value),
    },
    { protect: true },
  );
}

function password(id: string) {
  const secret = new random.RandomBytes(
    `${id}Bytes`,
    { length: 32 },
    { protect: true },
  );
  return parameter(id, secret.hex).value;
}

export function createPasswords() {
  return {
    postgres: password('PostgresPassword'),
    redis: password('RedisPassword'),
    sonic: password('SonicPassword'),
    redisPassword: password('WebRedisPassword'),
    revalidateSecret: password('RevalidateSecret'),
  };
}
