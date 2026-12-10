`timescale 1ns/1ps

// 四档 SPI 从片测试台：
// 零档（CPOL0/CPHA0）全量读写与装帧；一档（CPOL0/CPHA1）抽测穿插；
// 二档/三档做身份读回抽测。每条 ROW 带时序档号，供后端按档对拍。
module tb_spi_slave;
    reg clk = 0;
    reg rst_n = 0;
    reg [1:0] mode_sel = 0;
    reg cs_n = 1;
    reg sclk = 0;
    reg mosi = 0;
    wire miso;
    wire busy;
    wire [7:0] reg_id, reg_status, reg_ctrl, reg_data, reg_count, reg_flags, reg_shadow, reg_ver;

    always #5 clk = ~clk; // 100MHz 系统钟

    spi_slave_top dut (
        .clk(clk), .rst_n(rst_n), .mode_sel(mode_sel),
        .cs_n(cs_n), .sclk(sclk), .mosi(mosi), .miso(miso), .busy(busy),
        .reg_id(reg_id), .reg_status(reg_status), .reg_ctrl(reg_ctrl), .reg_data(reg_data),
        .reg_count(reg_count), .reg_flags(reg_flags), .reg_shadow(reg_shadow), .reg_ver(reg_ver)
    );

    integer cycle;
    integer fail;
    integer i;
    reg [7:0] rx;

    task sys_tick;
        begin
            @(posedge clk);
            #1;
            cycle = cycle + 1;
            $display("ROW %0d mode=%0d cs=%0d sclk=%0d mosi=%0d miso=%0d busy=%0d id=%02h st=%02h ct=%02h da=%02h cn=%02h fl=%02h sh=%02h ve=%02h",
                cycle, mode_sel, cs_n, sclk, mosi, miso, busy,
                reg_id, reg_status, reg_ctrl, reg_data, reg_count, reg_flags, reg_shadow, reg_ver);
        end
    endtask

    // 单比特收发：按当前 mode_sel 选择采样边/更新边与空闲电平。
    // 每个电平保持两个系统钟，保证从片同步器采到边沿。
    task spi_bit;
        input  mosi_bit;
        output miso_bit;
        begin
            case (mode_sel)
                2'd0: begin // 空闲低：上升采样、下降更新
                    mosi = mosi_bit;
                    repeat (2) sys_tick;
                    sclk = 1;
                    repeat (2) sys_tick;
                    miso_bit = miso;
                    sclk = 0;
                    repeat (2) sys_tick;
                end
                2'd1: begin // 空闲低：上升更新、下降采样
                    sclk = 1;
                    repeat (2) sys_tick;
                    mosi = mosi_bit;
                    repeat (2) sys_tick;
                    sclk = 0;
                    repeat (2) sys_tick;
                    miso_bit = miso;
                end
                2'd2: begin // 空闲高：下降采样、上升更新
                    mosi = mosi_bit;
                    repeat (2) sys_tick;
                    sclk = 0;
                    repeat (2) sys_tick;
                    miso_bit = miso;
                    sclk = 1;
                    repeat (2) sys_tick;
                end
                default: begin // 三档：空闲高：下降更新、上升采样
                    sclk = 0;
                    repeat (2) sys_tick;
                    mosi = mosi_bit;
                    repeat (2) sys_tick;
                    sclk = 1;
                    repeat (2) sys_tick;
                    miso_bit = miso;
                end
            endcase
        end
    endtask

    task spi_byte;
        input  [7:0] din;
        output [7:0] dout;
        integer b;
        reg mb;
        begin
            dout = 8'h00;
            for (b = 7; b >= 0; b = b - 1) begin
                spi_bit(din[b], mb);
                dout = {dout[6:0], mb};
            end
        end
    endtask

    task spi_idle_level;
        begin
            sclk = (mode_sel >= 2'd2) ? 1'b1 : 1'b0;
            mosi = 1'b0;
        end
    endtask

    task spi_write8;
        input [6:0] a;
        input [7:0] v;
        reg [7:0] dummy;
        begin
            spi_idle_level;
            cs_n = 0;
            repeat (3) sys_tick;
            spi_byte({1'b1, a}, dummy);
            spi_byte(v, dummy);
            cs_n = 1;
            spi_idle_level;
            repeat (4) sys_tick;
        end
    endtask

    task spi_read8;
        input  [6:0] a;
        output [7:0] v;
        reg [7:0] dummy;
        begin
            spi_idle_level;
            cs_n = 0;
            repeat (3) sys_tick;
            spi_byte({1'b0, a}, dummy);
            spi_byte(8'h00, v);
            cs_n = 1;
            spi_idle_level;
            repeat (4) sys_tick;
        end
    endtask

    // 切档：先回到片选释放与对应空闲电平，再换 mode_sel
    task switch_mode;
        input [1:0] m;
        begin
            cs_n = 1;
            mode_sel = m;
            spi_idle_level;
            repeat (4) sys_tick;
        end
    endtask

    initial begin
        cycle = 0;
        fail = 0;
        $display("BEGIN spislave tb");
        mode_sel = 0;
        cs_n = 1;
        sclk = 0;
        mosi = 0;
        rst_n = 0;
        repeat (5) sys_tick;
        rst_n = 1;
        repeat (3) sys_tick;

        // —— 零档全量开始，一档抽测穿插 ——

        // B01 零档读身份
        spi_read8(7'h00, rx);
        if (rx !== 8'hA5) begin $display("FAIL m0 id got=%02h", rx); fail = fail + 1; end
        if (reg_id !== 8'hA5) begin $display("FAIL m0 reg_id"); fail = fail + 1; end

        // 一档抽测：身份读回（独立实例，复位值应同为 A5）
        switch_mode(2'd1);
        spi_read8(7'h00, rx);
        if (rx !== 8'hA5) begin $display("FAIL m1 id got=%02h", rx); fail = fail + 1; end
        if (busy !== 1'b0) begin $display("FAIL m1 busy after read"); fail = fail + 1; end

        // 回零档：写数据并读回、影子跟随
        switch_mode(2'd0);
        spi_write8(7'h03, 8'h5C);
        if (reg_data !== 8'h5C) begin $display("FAIL data write got=%02h", reg_data); fail = fail + 1; end
        if (reg_shadow !== 8'h5C) begin $display("FAIL shadow"); fail = fail + 1; end
        spi_read8(7'h03, rx);
        if (rx !== 8'h5C) begin $display("FAIL data read got=%02h", rx); fail = fail + 1; end

        // 一档抽测：写读数据格（本档独立寄存器空间）
        switch_mode(2'd1);
        spi_write8(7'h03, 8'h6A);
        if (reg_data !== 8'h6A) begin $display("FAIL m1 data write got=%02h", reg_data); fail = fail + 1; end
        if (reg_shadow !== 8'h6A) begin $display("FAIL m1 shadow"); fail = fail + 1; end
        spi_read8(7'h03, rx);
        if (rx !== 8'h6A) begin $display("FAIL m1 data read got=%02h", rx); fail = fail + 1; end

        // 回零档：控制写通
        switch_mode(2'd0);
        spi_write8(7'h02, 8'h11);
        if (reg_ctrl !== 8'h11) begin $display("FAIL ctrl"); fail = fail + 1; end

        // 一档抽测：忙灯收口与计数前进
        switch_mode(2'd1);
        if (busy !== 1'b0) begin $display("FAIL m1 busy stuck"); fail = fail + 1; end
        if (reg_count < 8'h02) begin $display("FAIL m1 count=%02h", reg_count); fail = fail + 1; end

        // 回零档：禁写身份
        switch_mode(2'd0);
        spi_write8(7'h00, 8'hFF);
        if (reg_id !== 8'hA5) begin $display("FAIL id overwritten"); fail = fail + 1; end
        if ((reg_flags & 8'h02) == 0) begin $display("FAIL flags no protect"); fail = fail + 1; end

        // 零档计数应前进
        if (reg_count < 8'h03) begin $display("FAIL count=%02h", reg_count); fail = fail + 1; end

        // 零档片选中途抬起
        cs_n = 0;
        repeat (2) sys_tick;
        mosi = 1; sclk = 1; repeat (2) sys_tick; sclk = 0; repeat (2) sys_tick;
        cs_n = 1;
        spi_idle_level;
        repeat (4) sys_tick;
        if ((reg_flags & 8'h01) == 0) begin $display("FAIL mid abort flag"); fail = fail + 1; end

        // 零档复位清零可写寄存器，身份版本保留
        rst_n = 0;
        repeat (3) sys_tick;
        rst_n = 1;
        repeat (3) sys_tick;
        if (reg_data !== 8'h00 || reg_ctrl !== 8'h00 || reg_count !== 8'h00) begin
            $display("FAIL reset clear"); fail = fail + 1;
        end
        if (reg_id !== 8'hA5 || reg_ver !== 8'h31) begin
            $display("FAIL reset keep id/ver"); fail = fail + 1;
        end

        // 零档复位后再写一笔
        spi_write8(7'h03, 8'hA0);
        if (reg_data !== 8'hA0) begin $display("FAIL post-reset write"); fail = fail + 1; end

        // 零档版本只读读回
        spi_read8(7'h07, rx);
        if (rx !== 8'h31) begin $display("FAIL ver read %02h", rx); fail = fail + 1; end

        // 零档连续两笔写
        spi_write8(7'h02, 8'h22);
        spi_write8(7'h03, 8'h33);
        if (reg_ctrl !== 8'h22 || reg_data !== 8'h33) begin
            $display("FAIL multi write"); fail = fail + 1;
        end

        if (busy !== 1'b0) begin $display("FAIL busy stuck"); fail = fail + 1; end

        // 二档/三档身份抽测：高空闲时钟两档也应能读回 A5
        switch_mode(2'd2);
        spi_read8(7'h00, rx);
        if (rx !== 8'hA5) begin $display("FAIL m2 id got=%02h", rx); fail = fail + 1; end

        switch_mode(2'd3);
        spi_read8(7'h00, rx);
        if (rx !== 8'hA5) begin $display("FAIL m3 id got=%02h", rx); fail = fail + 1; end
        if (busy !== 1'b0) begin $display("FAIL m3 busy after read"); fail = fail + 1; end

        // 回零档收口，末态停在零档
        switch_mode(2'd0);
        if (busy !== 1'b0) begin $display("FAIL final busy"); fail = fail + 1; end

        if (fail == 0)
            $display("PASS all");
        else
            $display("FAIL count=%0d", fail);
        $finish;
    end
endmodule
