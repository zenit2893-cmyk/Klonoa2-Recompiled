    if(targetPc==0x1a6300u && sourcePc==0x1a4128u){
        static const bool watch=std::getenv("KL_PAL_CHECK")||std::getenv("KL_LEVEL");
        if(watch){
            auto& vision=*reinterpret_cast<uint32_t*>(rdram+0x377be4);
            auto& init=*reinterpret_cast<uint32_t*>(rdram+0x377f34);
            auto *mode=reinterpret_cast<uint32_t*>(rdram+0x380278);
            auto frame=*reinterpret_cast<uint32_t*>(rdram+0x377bec);
            static unsigned last=~0u,stage=~0u,count=0,stable=0;
            unsigned now=(mode[0]<<24)|(mode[1]<<16)|(mode[2]<<8)|mode[3];
            if(stage!=vision || now!=last || ++count%120==0){
                std::fprintf(stderr,"[level] vision=%04x init=%04x modes=%08x fr=%u count=%u\n",vision,init,now,frame,count);
                if(stage!=vision||now!=last)stable=0;
                last=now;stage=vision;
            }
            static const bool drive=std::getenv("KL_DRIVE") && std::getenv("KL_PAL_CHECK");
            extern std::atomic<bool> klGoRight;
            klGoRight.store(drive && vision<0x1e00 && frame>=110 && frame<480);
            if(vision<0x1e00 && mode[3]==2 && frame%30==0){
                auto player=*reinterpret_cast<uint32_t*>(rdram+0x377f6c)&0x1ffffff;
                auto life=*reinterpret_cast<int*>(rdram+0x377fe0);
                if(player>=0x100000 && player<=0x1ffffb0){
                    float pos[3];std::memcpy(pos,rdram+player+0x30,12);
                    std::fprintf(stderr,"[player] %04x fr=%u hp=%d pos=%.2f %.2f %.2f\n",vision,frame,life,pos[0],pos[1],pos[2]);
                }
            }
            static unsigned target=std::getenv("KL_LEVEL")?std::strtoul(std::getenv("KL_LEVEL"),nullptr,16):0;
            if(target && target<0x1e00 && vision==0x1e00 && mode[2]==1 && mode[3]==2 && ++stable==30){
                std::fprintf(stderr,"[level] request=%04x\n",target);
                init=target;target=0;
            }
        }
    }

