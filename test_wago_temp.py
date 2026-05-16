from pymodbus.client import ModbusTcpClient
import time
import os

# --- ตั้งค่า ---
IP_ADDRESS = "192.168.1.64"  # IP ของ WAGO
PORT = 502
START_ADDR = 0    # เริ่มอ่านที่ Address 0
COUNT = 20        # อ่านมาดู 20 ตัวแรก (น่าจะครอบคลุมทั้งหมด)

def clear_screen():
    os.system('cls' if os.name == 'nt' else 'clear')

def main():
    print(f"Connecting to WAGO at {IP_ADDRESS}...")
    client = ModbusTcpClient(IP_ADDRESS, port=PORT)
    
    if not client.connect():
        print("❌ เชื่อมต่อไม่ได้! (เช็คสาย LAN หรือปิดโปรแกรม WAGO Check ก่อน)")
        return

    print("✅ เชื่อมต่อสำเร็จ! กำลังอ่านค่าสดๆ...")
    print("------------------------------------------------")
    print("คำแนะนำ: ลองเอามือจับหัววัดให้ร้อนขึ้น แล้วดูว่าช่องไหนเลขขยับ")
    print("------------------------------------------------")
    time.sleep(2)

    try:
        while True:
            # อ่านค่า Input Registers (Function Code 04)
            # WAGO ส่วนใหญ่เก็บค่า Analog ไว้ที่ Input Register
            rr = client.read_input_registers(address=START_ADDR, count=COUNT, slave=1)

            if rr.isError():
                print("⚠️ อ่านค่าผิดพลาด")
            else:
                clear_screen()
                print(f"--- WAGO LIVE MONITOR ({IP_ADDRESS}) ---")
                print(f"{'Addr':<6} | {'Raw Value':<10} | {'Temp (°C)':<10}")
                print("-" * 35)
                
                for i, value in enumerate(rr.registers):
                
                    real_temp = value / 10.0
                    
                    # ไฮไลท์ค่าที่ดูเหมือนอุณหภูมิห้อง (20-40 องศา) หรือร้อนกว่า
                    marker = ""
                    if 20.0 <= real_temp <= 100.0: 
                        marker = "<-- น่าจะตัวนี้?"
                    
                    print(f"{START_ADDR + i:<6} | {value:<10} | {real_temp:<10.1f} {marker}")

                print("-" * 35)
                print("กด Ctrl+C เพื่อออก")
            
            time.sleep(0.5) # อัพเดททุกครึ่งวินาที

    except KeyboardInterrupt:
        print("\nจบการทำงาน")
    finally:
        client.close()

if __name__ == "__main__":
    main()