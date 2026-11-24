// On-Demand Web Bluetooth ESC/POS 58mm Thermal Printer Utility

import {
  formatOrderCode,
  OrderData,
} from "@/app/orders/_internal/hooks/use-orders";

const COMMON_PRINTER_SERVICES = [
  "000018f0-0000-1000-8000-00805f9b34fb",
  "e7810a71-73ae-499d-8c15-faa9aef0c3f2",
  "49535343-fe7d-4ae5-8fa9-9fafd205e455",
  "0000ff00-0000-1000-8000-00805f9b34fb",
  "0000ffe0-0000-1000-8000-00805f9b34fb",
  "0000fee7-0000-1000-8000-00805f9b34fb",
];

// Minimal Web Bluetooth TypeScript declarations
interface BleCharacteristic {
  properties: {
    write?: boolean;
    writeWithoutResponse?: boolean;
  };
  writeValue?: (value: BufferSource) => Promise<void>;
  writeValueWithResponse?: (value: BufferSource) => Promise<void>;
  writeValueWithoutResponse?: (value: BufferSource) => Promise<void>;
}

interface BleService {
  getCharacteristics: () => Promise<BleCharacteristic[]>;
}

interface BleGattServer {
  connected: boolean;
  connect: () => Promise<BleGattServer>;
  getPrimaryServices: () => Promise<BleService[]>;
}

interface BleDevice {
  name?: string;
  gatt?: BleGattServer;
}

let cachedDevice: BleDevice | null = null;
let cachedCharacteristic: BleCharacteristic | null = null;

export function isWebBluetoothSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof navigator !== "undefined" &&
    "bluetooth" in navigator
  );
}

export function getConnectedPrinterName(): string | null {
  if (cachedDevice?.gatt?.connected) {
    return cachedDevice.name || "Bluetooth Printer";
  }
  return null;
}

async function resolveWritableCharacteristic(
  device: BleDevice
): Promise<BleCharacteristic> {
  if (!device.gatt) {
    throw new Error("Selected Bluetooth device does not support GATT.");
  }

  const server = device.gatt.connected
    ? device.gatt
    : await device.gatt.connect();

  const services = await server.getPrimaryServices();
  let fallbackChar: BleCharacteristic | null = null;

  for (const service of services) {
    try {
      const chars = await service.getCharacteristics();
      for (const ch of chars) {
        // Prefer acknowledged GATT write so bitmap packets are never dropped
        if (ch.properties.write) {
          return ch;
        }
        if (!fallbackChar && ch.properties.writeWithoutResponse) {
          fallbackChar = ch;
        }
      }
    } catch {
      // continue scanning other services
    }
  }

  if (fallbackChar) {
    return fallbackChar;
  }

  throw new Error(
    "No writable print characteristic found on this Bluetooth device."
  );
}

export async function connectBluetoothPrinterOnDemand(
  forcePrompt = false
): Promise<{ deviceName: string; characteristic: BleCharacteristic }> {
  if (!isWebBluetoothSupported()) {
    throw new Error(
      "Web Bluetooth is not supported on this browser. Please use Chrome/Edge on Android or Desktop, or use Save Bill (PDF)."
    );
  }

  if (!forcePrompt && cachedDevice?.gatt?.connected && cachedCharacteristic) {
    return {
      deviceName: cachedDevice.name || "Bluetooth Printer",
      characteristic: cachedCharacteristic,
    };
  }

  if (!forcePrompt && cachedDevice?.gatt) {
    try {
      const ch = await resolveWritableCharacteristic(cachedDevice);
      cachedCharacteristic = ch;
      return {
        deviceName: cachedDevice.name || "Bluetooth Printer",
        characteristic: ch,
      };
    } catch {
      // fall through to requestDevice prompt
    }
  }

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const navBluetooth = (navigator as any).bluetooth;
  const device: BleDevice = await navBluetooth.requestDevice({
    acceptAllDevices: true,
    optionalServices: COMMON_PRINTER_SERVICES,
  });

  const characteristic = await resolveWritableCharacteristic(device);
  cachedDevice = device;
  cachedCharacteristic = characteristic;

  return {
    deviceName: device.name || "Bluetooth Printer",
    characteristic,
  };
}

const LINE_WIDTH = 32; // Standard 58mm thermal character width

function padLeftRight(left: string, right: string, width = LINE_WIDTH): string {
  const cleanLeft = left.trim();
  const cleanRight = right.trim();
  const space = width - cleanLeft.length - cleanRight.length;
  if (space <= 1) {
    return `${cleanLeft.slice(0, Math.max(1, width - cleanRight.length - 1))} ${cleanRight}`;
  }
  return cleanLeft + " ".repeat(space) + cleanRight;
}

function padMetadataLeftRight(
  left: string,
  right: string,
  width = LINE_WIDTH
): string {
  const cleanLeft = left.trim();
  const cleanRight = right.trim();
  const space = width - cleanLeft.length - cleanRight.length;
  if (space <= 1) {
    const maxRight = Math.max(1, width - cleanLeft.length - 1);
    return `${cleanLeft} ${cleanRight.slice(0, maxRight)}`;
  }
  return cleanLeft + " ".repeat(space) + cleanRight;
}

function formatRp(amount: number): string {
  return `RP${Math.round(amount || 0).toLocaleString("id-ID")}`;
}

function formatReceiptDateTime(iso: string): string {
  try {
    const d = new Date(iso);
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()} ${pad(
      d.getHours()
    )}:${pad(d.getMinutes())}`;
  } catch {
    return iso;
  }
}

async function loadLogoEscPosRasterBands(
  imageUrl: string,
  targetWidth = 176,
  bandHeight = 24
): Promise<Uint8Array[]> {
  if (typeof window === "undefined") return [];
  try {
    const img = new window.Image();
    img.crossOrigin = "anonymous";
    await new Promise<void>((resolve, reject) => {
      img.onload = () => resolve();
      img.onerror = () => reject(new Error("Logo load error"));
      img.src = imageUrl;
    });

    const width = Math.ceil(targetWidth / 8) * 8; // Must be multiple of 8
    const height = Math.max(1, Math.round((img.height / img.width) * width));

    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) return [];

    ctx.fillStyle = "#FFFFFF";
    ctx.fillRect(0, 0, width, height);
    ctx.drawImage(img, 0, 0, width, height);

    const imgData = ctx.getImageData(0, 0, width, height).data;
    const bytesPerRow = width / 8;
    const rasterData = new Uint8Array(bytesPerRow * height);

    for (let y = 0; y < height; y++) {
      for (let xByte = 0; xByte < bytesPerRow; xByte++) {
        let byteVal = 0;
        for (let bit = 0; bit < 8; bit++) {
          const x = xByte * 8 + bit;
          const idx = (y * width + x) * 4;
          const r = imgData[idx];
          const g = imgData[idx + 1];
          const b = imgData[idx + 2];
          const a = imgData[idx + 3];
          const lum = a < 128 ? 255 : 0.299 * r + 0.587 * g + 0.114 * b;
          if (lum < 165) {
            byteVal |= 1 << (7 - bit);
          }
        }
        rasterData[y * bytesPerRow + xByte] = byteVal;
      }
    }

    // Slice into horizontal bands (24 rows per GS v 0 command) so 58mm printer buffer never overflows
    const bands: Uint8Array[] = [];
    const xL = bytesPerRow & 0xff;
    const xH = (bytesPerRow >> 8) & 0xff;

    for (let startY = 0; startY < height; startY += bandHeight) {
      const sliceHeight = Math.min(bandHeight, height - startY);
      const yL = sliceHeight & 0xff;
      const yH = (sliceHeight >> 8) & 0xff;

      const header = new Uint8Array([0x1d, 0x76, 0x30, 0x00, xL, xH, yL, yH]);
      const byteStart = startY * bytesPerRow;
      const byteEnd = (startY + sliceHeight) * bytesPerRow;
      const sliceBytes = rasterData.subarray(byteStart, byteEnd);

      const band = new Uint8Array(header.length + sliceBytes.length);
      band.set(header, 0);
      band.set(sliceBytes, header.length);
      bands.push(band);
    }

    return bands;
  } catch {
    return [];
  }
}

async function writeBleBuffer(
  characteristic: BleCharacteristic,
  data: Uint8Array,
  chunkSize = 20,
  delayMs = 28
): Promise<void> {
  for (let i = 0; i < data.length; i += chunkSize) {
    const slice = data.slice(i, i + chunkSize);
    let sent = false;

    // 1. Prefer acknowledged write (writeValueWithResponse) so the printer never drops bitmap bytes
    if (characteristic.properties.write && characteristic.writeValueWithResponse) {
      try {
        await characteristic.writeValueWithResponse(slice);
        sent = true;
      } catch {
        // fallback below
      }
    }

    // 2. Standard writeValue
    if (!sent && characteristic.properties.write && characteristic.writeValue) {
      try {
        await characteristic.writeValue(slice);
        sent = true;
      } catch {
        // fallback below
      }
    }

    // 3. Fallback to writeValueWithoutResponse
    if (!sent && characteristic.writeValueWithoutResponse) {
      await characteristic.writeValueWithoutResponse(slice);
      sent = true;
    } else if (!sent && characteristic.writeValue) {
      await characteristic.writeValue(slice);
    }

    await new Promise((r) => setTimeout(r, delayMs));
  }
}

export async function printReceiptViaBluetooth(
  order: OrderData,
  productLookup: Record<string, string>,
  forceNewDevice = false,
  wifiSettings?: { wifi_ssid: string; wifi_password: string }
): Promise<string> {
  const { deviceName, characteristic } = await connectBluetoothPrinterOnDemand(
    forceNewDevice
  );

  const encoder = new TextEncoder();
  const chunks: Uint8Array[] = [];
  const pushBytes = (arr: number[] | Uint8Array) =>
    chunks.push(arr instanceof Uint8Array ? arr : new Uint8Array(arr));
  const pushLine = (text = "") => chunks.push(encoder.encode(text + "\n"));

  const orderCode = `#${formatOrderCode(order)}`.toUpperCase();
  const cashier = (order.cashier_name || "Cashier").toUpperCase();
  const orderType =
    order.order_type === "dine_in" ? "DINE-IN" : "TAKEAWAY";
  const customerName = (order.customer_name || "GUEST").toUpperCase();
  const divider = "-".repeat(LINE_WIDTH);
  const doubleDivider = "=".repeat(LINE_WIDTH);
  const wifiSsid = wifiSettings?.wifi_ssid || "Sukasan";
  const wifiPassword = wifiSettings?.wifi_password || "Buttercloud";

  // Initialize printer, add top margin feed line so top of SUKASAN COFFEE isn't clipped
  pushBytes([0x1b, 0x40]); // ESC @
  pushLine(""); // Top paper margin below tear edge
  pushBytes([0x1b, 0x33, 22]); // ESC 3 22 (compact line spacing)
  pushBytes([0x1b, 0x45, 0x01]); // ESC E 1 (Bold ON globally)

  // Center align header
  pushBytes([0x1b, 0x61, 0x01]);
  pushLine("SUKASAN COFFEE");
  pushLine("Jl. Achmad Nadjamuddin No.21,");
  pushLine("Dulalowo Timur, Kota Tengah");
  pushLine(divider);
  pushLine(formatReceiptDateTime(order.created_at));

  // Left align metadata (preserve full ORDER # and TYPE on left)
  pushBytes([0x1b, 0x61, 0x00]);
  pushLine(padMetadataLeftRight(`ORDER: ${orderCode}`, `CASHIER: ${cashier}`));
  pushLine(padMetadataLeftRight(`TYPE: ${orderType}`, `NAME: ${customerName}`));
  pushLine(divider);

  // Items
  for (let i = 0; i < order.items.length; i++) {
    const item = order.items[i];
    const name = (
      item.product_name ||
      productLookup[item.product_id] ||
      `ITEM #${i + 1}`
    ).toUpperCase();
    const qtySuffix = item.quantity > 1 ? ` (X${item.quantity})` : "";
    pushLine(padLeftRight(`${name}${qtySuffix}`, formatRp(item.line_total)));
    if (item.item_notes) {
      pushLine(`  NOTES: ${item.item_notes}`);
    }
  }

  pushLine(doubleDivider);
  pushLine(padLeftRight("SUBTOTAL:", formatRp(order.subtotal_amount)));
  if (order.discount_amount > 0) {
    pushLine(padLeftRight("DISCOUNT:", `-${formatRp(order.discount_amount)}`));
  }
  pushLine(padLeftRight("TOTAL:", formatRp(order.total_amount)));

  pushLine(divider);
  const pmLabel =
    order.payment_status === "unpaid"
      ? "OPEN BILL"
      : (order.payment_method || "CASH").toUpperCase();
  pushLine(padLeftRight("PAYMENT METHOD:", pmLabel));
  if (order.payment_breakdown && order.payment_breakdown.length > 0) {
    for (const part of order.payment_breakdown) {
      pushLine(
        padLeftRight(
          `  - ${part.payment_method.toUpperCase()}`,
          formatRp(part.amount)
        )
      );
    }
  }
  const amountPaid =
    order.payment_status === "unpaid"
      ? 0
      : order.payment_breakdown && order.payment_breakdown.length > 0
      ? order.total_amount + (order.change_given || 0)
      : order.cash_amount_received || order.total_amount;
  pushLine(padLeftRight("AMOUNT PAID:", formatRp(amountPaid)));
  pushLine(padLeftRight("CHANGE:", formatRp(order.change_given || 0)));
  pushLine(divider);

  // Center align footer + WiFi
  pushBytes([0x1b, 0x61, 0x01]);
  pushLine(`WIFI: ${wifiSsid}`);
  pushLine(`PASSWORD: ${wifiPassword}`);
  pushLine("THANK YOU FOR YOUR ORDER!");

  // 1. Transmit text body
  const textLen = chunks.reduce((acc, c) => acc + c.length, 0);
  const textPayload = new Uint8Array(textLen);
  let offset = 0;
  for (const c of chunks) {
    textPayload.set(c, offset);
    offset += c.length;
  }
  await writeBleBuffer(characteristic, textPayload, 20, 22);
  await new Promise((r) => setTimeout(r, 100));

  // 2. Transmit Cat Coffee Logo in compact 16-row horizontal bands (144px wide = 288 bytes/band)
  // using 20-byte BLE base-MTU packets and acknowledged writes so zero bitmap bytes drop
  const logoBands = await loadLogoEscPosRasterBands(
    "/logo/sukasan_logo_bw.png",
    144,
    16
  );
  for (const band of logoBands) {
    await writeBleBuffer(characteristic, band, 20, 30);
    await new Promise((r) => setTimeout(r, 115));
  }

  // 3. Restore default line spacing & feed 4 blank lines so bottom of logo clears the tear bar
  const footerFeed = new Uint8Array([
    0x1b, 0x32, // ESC 2 (default line spacing)
    0x0a,
    0x1b, 0x64, 0x04, // ESC d 4 (print & feed 4 lines)
    0x0a, 0x0a,
  ]);
  await writeBleBuffer(characteristic, footerFeed, 20, 25);

  return deviceName;
}
