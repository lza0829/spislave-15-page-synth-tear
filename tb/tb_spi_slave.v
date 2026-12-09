`timescale 1ns/1ps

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

    // Mode0：空闲时钟低；落下片选后，每比特：置MOSI → 起时钟采样 → 落时钟更新
    task spi_byte_mode0;
        input [7:0] din;
        output [7:0] dout;
        integer b;
        begin
            dout = 8'h00;
            for (b = 7; b >= 0; b = b - 1) begin
                mosi = din[b];
                repeat (2) sys_tick;
                sclk = 1; // sample
                repeat (2) sys_tick;
                dout = {dout[6:0], miso};
                sclk = 0; // update
                repeat (2) sys_tick;
            end
        end
    endtask

    task spi_write8;
        input [6:0] a;
        input [7:0] v;
        reg [7:0] dummy;
        begin
            cs_n = 0;
            repeat (3) sys_tick;
            spi_byte_mode0({1'b1, a}, dummy);
            spi_byte_mode0(v, dummy);
            cs_n = 1;
            sclk = 0;
            mosi = 0;
            repeat (4) sys_tick;
        end
    endtask

    task spi_read8;
        input [6:0] a;
        output [7:0] v;
        reg [7:0] dummy;
        begin
            cs_n = 0;
            repeat (3) sys_tick;
            spi_byte_mode0({1'b0, a}, dummy);
            spi_byte_mode0(8'h00, v);
            cs_n = 1;
            sclk = 0;
            mosi = 0;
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

        // 读身份
        spi_read8(7'h00, rx);
        if (rx !== 8'hA5) begin $display("FAIL id got=%02h", rx); fail = fail + 1; end
        if (reg_id !== 8'hA5) begin $display("FAIL reg_id"); fail = fail + 1; end

        // 写数据并读回
        spi_write8(7'h03, 8'h5C);
        if (reg_data !== 8'h5C) begin $display("FAIL data write got=%02h", reg_data); fail = fail + 1; end
        if (reg_shadow !== 8'h5C) begin $display("FAIL shadow"); fail = fail + 1; end
        spi_read8(7'h03, rx);
        if (rx !== 8'h5C) begin $display("FAIL data read got=%02h", rx); fail = fail + 1; end

        // 写控制
        spi_write8(7'h02, 8'h11);
        if (reg_ctrl !== 8'h11) begin $display("FAIL ctrl"); fail = fail + 1; end

        // 禁写身份
        spi_write8(7'h00, 8'hFF);
        if (reg_id !== 8'hA5) begin $display("FAIL id overwritten"); fail = fail + 1; end
        if ((reg_flags & 8'h02) == 0) begin $display("FAIL flags no protect"); fail = fail + 1; end

        // 计数应前进
        if (reg_count < 8'h03) begin $display("FAIL count=%02h", reg_count); fail = fail + 1; end

        // 片选中途抬起
        cs_n = 0;
        repeat (2) sys_tick;
        mosi = 1; sclk = 1; repeat (2) sys_tick; sclk = 0; repeat (2) sys_tick;
        cs_n = 1;
        repeat (4) sys_tick;
        if ((reg_flags & 8'h01) == 0) begin $display("FAIL mid abort flag"); fail = fail + 1; end

        // 复位清零可写寄存器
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

        // 再写一笔确认复位后可用
        spi_write8(7'h03, 8'hA0);
        if (reg_data !== 8'hA0) begin $display("FAIL post-reset write"); fail = fail + 1; end

        // 版本只读读回
        spi_read8(7'h07, rx);
        if (rx !== 8'h31) begin $display("FAIL ver read %02h", rx); fail = fail + 1; end

        // 连续两笔写
        spi_write8(7'h02, 8'h22);
        spi_write8(7'h03, 8'h33);
        if (reg_ctrl !== 8'h22 || reg_data !== 8'h33) begin
            $display("FAIL multi write"); fail = fail + 1;
        end

        if (busy !== 1'b0) begin $display("FAIL busy stuck"); fail = fail + 1; end

        if (fail == 0)
            $display("PASS all");
        else
            $display("FAIL count=%0d", fail);
        $finish;
    end
endmodule
