export type JsonObject = Record<string, unknown>;

export function base64UrlToBuffer(value: string): ArrayBuffer {
  const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes.buffer;
}

export function bufferToBase64Url(buffer: ArrayBuffer | null): string | null {
  if (!buffer) {
    return null;
  }
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let index = 0; index < bytes.length; index += 1) {
    binary += String.fromCharCode(bytes[index]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function descriptors(value: unknown): PublicKeyCredentialDescriptor[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.map((item) => {
    const descriptor = item as JsonObject;
    return {
      ...(descriptor as unknown as PublicKeyCredentialDescriptor),
      id: base64UrlToBuffer(String(descriptor.id)),
    };
  });
}

export function supportsPasskeys(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.PublicKeyCredential !== "undefined" &&
    typeof navigator !== "undefined" &&
    typeof navigator.credentials !== "undefined"
  );
}

export function toCreationOptions(options: JsonObject): PublicKeyCredentialCreationOptions {
  const user = options.user as JsonObject;
  return {
    ...(options as unknown as PublicKeyCredentialCreationOptions),
    challenge: base64UrlToBuffer(String(options.challenge)),
    user: {
      ...(user as unknown as PublicKeyCredentialUserEntity),
      id: base64UrlToBuffer(String(user.id)),
    },
    excludeCredentials: descriptors(options.excludeCredentials),
  };
}

export function toRequestOptions(options: JsonObject): PublicKeyCredentialRequestOptions {
  return {
    ...(options as unknown as PublicKeyCredentialRequestOptions),
    challenge: base64UrlToBuffer(String(options.challenge)),
    allowCredentials: descriptors(options.allowCredentials),
  };
}

function serializeCommon(credential: PublicKeyCredential): JsonObject {
  const response = credential.response as AuthenticatorResponse & {
    getTransports?: () => AuthenticatorTransport[];
  };
  const transports =
    typeof response.getTransports === "function" ? response.getTransports() : undefined;
  return {
    id: credential.id,
    rawId: bufferToBase64Url(credential.rawId),
    type: credential.type,
    authenticatorAttachment: credential.authenticatorAttachment ?? undefined,
    clientExtensionResults: credential.getClientExtensionResults(),
    transports,
  };
}

export function serializeAssertion(credential: PublicKeyCredential): JsonObject {
  const assertion = credential.response as AuthenticatorAssertionResponse;
  return {
    ...serializeCommon(credential),
    response: {
      clientDataJSON: bufferToBase64Url(assertion.clientDataJSON),
      authenticatorData: bufferToBase64Url(assertion.authenticatorData),
      signature: bufferToBase64Url(assertion.signature),
      userHandle: bufferToBase64Url(assertion.userHandle),
    },
  };
}

export function serializeAttestation(credential: PublicKeyCredential): JsonObject {
  const attestation = credential.response as AuthenticatorAttestationResponse;
  return {
    ...serializeCommon(credential),
    response: {
      clientDataJSON: bufferToBase64Url(attestation.clientDataJSON),
      attestationObject: bufferToBase64Url(attestation.attestationObject),
      transports:
        typeof attestation.getTransports === "function"
          ? attestation.getTransports()
          : undefined,
    },
  };
}
