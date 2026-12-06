import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import cancelAckSchema from "../generated/analysis-cancel-ack.schema.json";
import runPacketSchema from "../generated/analysis-run-packet.schema.json";
import type { AnalysisCancelAck, RunPacket } from "../contracts/analysis-run";

const ajv = new Ajv2020({ allErrors: true, strict: false });
addFormats(ajv);

function validator<T>(schema: object) {
  const validate = ajv.compile<T>(schema);
  return (value: unknown): T => {
    if (!validate(value)) throw new Error("Incompatible analysis run contract");
    return value;
  };
}

export const parseRunPacket = validator<RunPacket>(runPacketSchema);
export const parseAnalysisCancelAck = validator<AnalysisCancelAck>(cancelAckSchema);
